"""Synchronize zcard-next catalog prices from the public PriceAI Price Radar."""
import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, DecimalException, ROUND_CEILING
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

LATEST_URL = "https://data.priceai.cc/latest.json"
DEFAULT_CONFIG = Path(__file__).resolve().parents[1] / "config.example.json"
PREFERENCE_MARGIN = Decimal("0.05")
MAX_AGE = timedelta(hours=2)
SOURCE_PREFIXES = {"16688-": "16688", "ldxp-": "链动小铺"}
ACTIVE_STOCK = {"in_stock", "low_stock"}


class SyncError(Exception):
    """An operational failure that can be reported without dumping request data."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request_json(url, label, method="GET", payload=None, token=None):
    headers = {"Accept": "application/json", "User-Agent": "PriceAI-Sync/1.0"}
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode("utf-8")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = Request(url, data=body, headers=headers, method=method)
    try:
        with build_opener(NoRedirect()).open(request, timeout=30) as response:
            document = json.load(response)
    except HTTPError as exc:
        raise SyncError(f"{label}: HTTP {exc.code}") from None
    except (OSError, ValueError) as exc:
        raise SyncError(f"{label}: request or JSON decoding failed ({type(exc).__name__})") from None
    if not isinstance(document, dict):
        raise SyncError(f"{label}: expected a JSON object")
    return document


def rate(value):
    result = Decimal(str(value))
    if not result.is_finite() or result < 0:
        raise ValueError("expected a finite nonnegative rate")
    return result


@dataclass(frozen=True)
class Rule:
    category_slug: str
    priceai_keywords: tuple[str, ...]
    include_keywords: tuple[str, ...]
    exclude_keywords: tuple[str, ...]
    preferred_merchants: tuple[str, ...]
    allowed_sources: tuple[str, ...]
    markup_rate: Decimal
    markup_fixed_cents: int
    min_profit_cents: int
    spike_threshold_rate: Decimal = Decimal("0.40")
    round_to_yuan: bool = True

    @classmethod
    def from_config(cls, data):
        rule = cls(**data)
        if not isinstance(rule.category_slug, str) or not re.fullmatch(r"[a-z0-9-]+", rule.category_slug):
            raise ValueError("invalid category_slug")
        for field in ("markup_fixed_cents", "min_profit_cents"):
            value = getattr(rule, field)
            if type(value) is not int or value < 0:
                raise ValueError(f"{field} must be a nonnegative integer")
        if type(rule.round_to_yuan) is not bool:
            raise ValueError("round_to_yuan must be a boolean")
        values = dict(data)
        for field in ("priceai_keywords", "include_keywords", "exclude_keywords",
                      "preferred_merchants", "allowed_sources"):
            items = getattr(rule, field)
            if not isinstance(items, list) or any(
                not isinstance(item, str) or not all(part.strip() for part in item.split("|"))
                for item in items
            ):
                raise ValueError(f"{field} must be a list of nonempty strings")
            values[field] = tuple(items)
        if not rule.priceai_keywords or not rule.allowed_sources:
            raise ValueError("priceai_keywords and allowed_sources must be nonempty")
        values["markup_rate"] = rate(rule.markup_rate)
        values["spike_threshold_rate"] = rate(rule.spike_threshold_rate)
        return cls(**values)


@dataclass(frozen=True)
class Offer:
    title: str
    merchant: str
    source: str
    cost_cents: int
    in_stock: bool
    offer_id: str = ""


@dataclass(frozen=True)
class OfferSet:
    offers: tuple[Offer, ...]
    complete: bool


def matches(group, value):
    return any(part.strip().casefold() in value for part in group.split("|"))


def fetch_priceai_offers(rules):
    """Fetch one public snapshot and collect the advertised rankings by slug."""
    latest = request_json(LATEST_URL, "PriceAI latest")
    now = datetime.now(timezone.utc)
    validate_snapshot(latest, now)
    snapshot_id = latest.get("snapshot_id")
    if not isinstance(snapshot_id, str) or not re.fullmatch(r"[A-Za-z0-9-]+", snapshot_id):
        raise SyncError("PriceAI: invalid snapshot ID")
    url = f"https://data.priceai.cc/v1/snapshots/{snapshot_id}.json"
    if latest.get("snapshot_url") != url:
        raise SyncError("PriceAI: unexpected snapshot URL")
    snapshot = cached_snapshot(url, snapshot_id)
    validate_snapshot(snapshot, now)
    products = snapshot.get("products")
    if (snapshot.get("snapshot_id") != snapshot_id or not isinstance(products, list)
            or not products or len(products) != latest.get("product_count")):
        raise SyncError("PriceAI: incomplete or mismatched snapshot")
    indexed = {}
    for product in products:
        slug = product["slug"]
        if slug in indexed:
            raise SyncError("PriceAI: duplicate product slug in snapshot")
        indexed[slug] = product

    results = {}
    for name, rule in rules.items():
        if rule.category_slug not in indexed:
            continue
        product = indexed[rule.category_slug]
        label = " ".join((product["name"], product["platform"], product.get("spec") or "")).casefold()
        if not all(matches(word, label) for word in rule.priceai_keywords):
            continue
        results[name] = parse_rankings(product, now)
    return results


def cached_snapshot(url, snapshot_id):
    # Keep one immutable snapshot across scheduled runs. Cache failures are optional.
    path = Path(tempfile.gettempdir()) / "zcard-priceai-sync-snapshot.json"
    try:
        cached = json.loads(path.read_bytes())
        if isinstance(cached, dict) and cached.get("snapshot_id") == snapshot_id:
            return cached
    except (OSError, ValueError):
        pass
    snapshot = request_json(url, "PriceAI snapshot")
    staged = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            staged = Path(stream.name)
            stream.write(json.dumps(snapshot, ensure_ascii=False).encode("utf-8"))
        staged.replace(path)
    except OSError:
        if staged is not None:
            try:
                staged.unlink(missing_ok=True)
            except OSError:
                pass
    return snapshot


def timestamp(value):
    if not isinstance(value, str):
        raise SyncError("PriceAI: missing timestamp")
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise SyncError("PriceAI: invalid timestamp") from None
    if result.tzinfo is None:
        raise SyncError("PriceAI: timestamp has no time zone")
    return result


def fresh(value, now):
    return -timedelta(minutes=5) <= now - timestamp(value) <= MAX_AGE


def validate_snapshot(document, now):
    if document.get("schema_version") != "price-radar.v1":
        raise SyncError("PriceAI: unsupported snapshot schema")
    if document.get("stale") is not False or not fresh(document.get("generated_at"), now):
        raise SyncError("PriceAI: stale snapshot")


def parse_rankings(product, now):
    if not fresh(product.get("snapshot_generated_at"), now):
        raise SyncError(f"PriceAI: stale ranking for {product['slug']}")
    top = product["top_offers"]
    presets = product["presets"]
    count = product["in_stock_count"]
    total = max(product["total"], product["offer_count"])
    if (not isinstance(top, list) or not isinstance(presets, list)
            or type(count) is not int or type(total) is not int
            or not 0 <= count <= total):
        raise SyncError("PriceAI: invalid ranking or stock counts")
    offers = {row["id"]: parse_offer(row, now) for row in top}
    complete_ranking = len(offers) == total
    has_stock_signal = any(row["status"] in ACTIVE_STOCK for row in top)
    for preset in presets:
        if fresh(preset["generated_at"], now):
            for row in preset["top_offers"]:
                has_stock_signal |= row["status"] in ACTIVE_STOCK
                if row["id"] not in offers:
                    offers[row["id"]] = parse_offer(row, now)
    complete = complete_ranking or (count == 0 and not has_stock_signal)
    return OfferSet(tuple(offers.values()), complete)


def parse_offer(row, now):
    source_id = row.get("source_id") or ""
    source = next((name for prefix, name in SOURCE_PREFIXES.items()
                   if source_id.startswith(prefix)), source_id)
    title, merchant, offer_id = row["title"], row["source_name"], row["id"]
    if not all(isinstance(item, str) and item.strip() for item in (title, merchant, offer_id)):
        raise SyncError("PriceAI: invalid offer identity")
    if row["currency"] != "CNY":
        return Offer(title, merchant, source, 0, False, offer_id)
    price = rate(row["price"]) * 100
    if price != price.to_integral_value():
        raise SyncError("PriceAI: unexpected sub-cent price")
    stock_count = row["stock_count"]
    min_order = row["min_order_quantity"]
    available = (
        row["status"] in ACTIVE_STOCK
        and row["effective_status"] == "available"
        and row["freshness_status"] == "fresh"
        and (not row.get("expires_at") or timestamp(row["expires_at"]) > now)
        and (stock_count is None or stock_count > 0)
        and (min_order is None or min_order == 1)
        and price > 0
    )
    return Offer(title, merchant, source, int(price), available, offer_id)


def filter_and_pick_best_offer(offers, rule):
    qualified = []
    for offer in offers:
        title = offer.title.casefold()
        if (offer.in_stock and offer.cost_cents > 0 and offer.source in rule.allowed_sources
                and all(matches(word, title) for word in rule.include_keywords)
                and not any(matches(word, title) for word in rule.exclude_keywords)):
            qualified.append(offer)
    if not qualified:
        return None
    cheapest = min(qualified, key=lambda offer: offer.cost_cents)
    price_limit = cheapest.cost_cents * (1 + PREFERENCE_MARGIN)
    preferred_names = {name.casefold() for name in rule.preferred_merchants}
    preferred = (
        offer for offer in qualified
        if offer.cost_cents <= price_limit and offer.merchant.casefold() in preferred_names
    )
    return min(preferred, key=lambda offer: offer.cost_cents, default=cheapest)


def compute_target_price_cents(cost_cents, rule):
    markup_price = cost_cents * (1 + rule.markup_rate) + rule.markup_fixed_cents
    floor = cost_cents + rule.min_profit_cents
    unit = 100 if rule.round_to_yuan else 1
    return int((max(markup_price, Decimal(floor)) / unit).to_integral_value(rounding=ROUND_CEILING)) * unit


def evaluate_sync_action(product, best_offer, rule):
    if product.get("is_locked"):
        return {"action": "skip_locked"}
    status = product.get("status", 0)
    if best_offer is None:
        return {"action": "delist", "changes": {"status": 0}} if status == 1 else {"action": "unchanged"}
    old_cost = product.get("factory_price_cents", 0)
    cost = best_offer.cost_cents
    if old_cost > 0 and abs(cost - old_cost) > old_cost * rule.spike_threshold_rate:
        return {"action": "skip_spike", "previous_cost_cents": old_cost, "offered_cost_cents": cost}
    changes = {
        "price_cents": compute_target_price_cents(cost, rule),
        "factory_price_cents": cost,
        "status": 1,
    }
    if any(product.get(field, 0) != value for field, value in changes.items()):
        return {"action": "update", "changes": changes}
    return {"action": "unchanged"}


def normalize_product(data):
    product = {re.sub(r"[A-Z]", lambda m: "_" + m[0].lower(), key): value
               for key, value in data.items()}
    for key in ("id", "price_cents", "factory_price_cents", "status", "sort", "points_required"):
        product[key] = int(product.get(key, 0))
    if product["id"] <= 0 or not isinstance(product.get("name"), str):
        raise SyncError("ZCard: invalid product ID or name")
    return product


class ZCardClient:
    def __init__(self, base_url):
        parsed = urlsplit(base_url)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
            raise SyncError("ZCARD_BASE_URL must be an HTTPS origin")
        self.api_url = base_url.rstrip("/") + "/api/v1/admin"
        self.token = None

    def request(self, path, method="GET", payload=None):
        return request_json(self.api_url + path, f"ZCard {method} {path}", method, payload, self.token)

    def login(self, username, password):
        data = self.request("/auth/login", "POST", {"username": username, "password": password})
        self.token = data.get("access_token") or data.get("accessToken")
        if not isinstance(self.token, str) or not self.token:
            raise SyncError("ZCard login returned no access token. Check credentials, CAPTCHA and TOTP.")

    def list_products(self):
        products = {}
        for page in range(1, 1001):
            data = self.request(f"/products?page={page}&page_size=100")
            total = int(data["total"])
            rows = data.get("products", [])
            if not isinstance(rows, list) or (not rows and len(products) < total):
                raise SyncError("ZCard: incomplete product listing")
            for row in rows:
                product = normalize_product(row)
                if product["id"] in products:
                    raise SyncError("ZCard: duplicate product ID during pagination")
                products[product["id"]] = product
            if len(products) == total:
                return list(products.values())
            if len(products) > total:
                break
        raise SyncError("ZCard: inconsistent product listing")

    def update_product(self, previous, changes):
        path = f"/products/{previous['id']}"
        current = normalize_product(self.request(path))
        guarded_fields = ("id", "name", "price_cents", "factory_price_cents", "status")
        if current.get("is_locked") or any(current[key] != previous[key] for key in guarded_fields):
            raise SyncError(f"ZCard: product {previous['id']} changed before apply")
        # PUT always writes these fields. The service preserves other fields when omitted.
        payload = {key: current[key] for key in (
            "status", "sort", "points_required", "factory_price_cents"
        )}
        payload.update(changes)
        saved = normalize_product(self.request(path, "PUT", payload))
        if saved["id"] != current["id"] or any(saved[key] != value for key, value in changes.items()):
            raise SyncError(f"ZCard: could not verify saved values for product {current['id']}")


def load_config(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    products = data["products"]
    if not isinstance(products, dict) or not products or any(not name.strip() for name in products):
        raise ValueError("config products must map exact store names to rules")
    return {name: Rule.from_config(rule) for name, rule in products.items()}


def run_sync(rules, client, apply, summary):
    products = client.list_products()
    offer_sets = fetch_priceai_offers(rules)
    pending = []
    for name, rule in rules.items():
        matching = [product for product in products if product["name"] == name]
        result = {"name": name, "applied": False}
        summary["actions"].append(result)
        if len(matching) != 1:
            result["action"] = "skip_ambiguous" if matching else "skip_missing"
        else:
            product = matching[0]
            result["product_id"] = product["id"]
            offer_set = offer_sets.get(name)
            if product.get("is_locked"):
                result["action"] = "skip_locked"
            elif offer_set is None:
                result["action"] = "skip_upstream_missing"
            else:
                best = filter_and_pick_best_offer(offer_set.offers, rule)
                if best is None and not offer_set.complete:
                    result["action"] = "skip_incomplete"
                else:
                    result.update(evaluate_sync_action(product, best, rule))
                    if best:
                        result["offer"] = {
                            "id": best.offer_id, "title": best.title, "merchant": best.merchant,
                            "source": best.source, "cost_cents": best.cost_cents,
                        }
                    if "changes" in result:
                        pending.append((product, result))
        if result["action"] not in {"skip_locked", "unchanged", "update", "delist"}:
            summary["alerts"].append({"name": name, "action": result["action"]})

    if apply:
        for product, result in pending:
            client.update_product(product, result["changes"])
            result["applied"] = True


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="preview changes (default)")
    mode.add_argument("--apply", action="store_true", help="write proposed changes to ZCard")
    parser.add_argument("--config", type=Path, help="rule file (overrides ZCARD_SYNC_CONFIG)")
    parser.add_argument("--json", action="store_true", help="emit one JSON summary")
    args = parser.parse_args(argv)
    summary = {"mode": "apply" if args.apply else "dry-run", "actions": [], "alerts": [], "error": None}
    try:
        config = args.config or Path(os.environ.get("ZCARD_SYNC_CONFIG") or DEFAULT_CONFIG)
        rules = load_config(config)
        credentials = [os.environ.get(key) for key in ("ZCARD_BASE_URL", "ZCARD_ADMIN_USER", "ZCARD_ADMIN_PASS")]
        if not all(credentials):
            raise SyncError("Set ZCARD_BASE_URL, ZCARD_ADMIN_USER and ZCARD_ADMIN_PASS")
        base_url, username, password = credentials
        client = ZCardClient(base_url)
        client.login(username, password)
        run_sync(rules, client, args.apply, summary)
    except SyncError as exc:
        summary["error"] = str(exc)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, DecimalException) as exc:
        summary["error"] = f"Invalid config or upstream response ({type(exc).__name__})"
    if args.json:
        print(json.dumps(summary, ensure_ascii=True))
    else:
        print(f"PriceAI sync ({summary['mode']})")
        for result in summary["actions"]:
            print(f"{result['name']}: {result['action']} {result.get('changes', '')}")
        if summary["error"]:
            print(summary["error"])
    return int(summary["error"] is not None)


if __name__ == "__main__":
    raise SystemExit(main())
