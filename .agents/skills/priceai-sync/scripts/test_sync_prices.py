import contextlib
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import sync_prices as sync


RULE = sync.Rule(
    category_slug="chatgpt-plus-recharge", priceai_keywords=("ChatGPT Plus",),
    include_keywords=("质保", "月卡|30天"), exclude_keywords=("无质保", "日抛", "试用"),
    preferred_merchants=("AI奥特曼",), allowed_sources=("16688", "链动小铺"),
    markup_rate=Decimal("0.10"), markup_fixed_cents=20, min_profit_cents=200,
)
OFFER = sync.Offer("Plus 月卡 质保", "正常商家", "16688", 1000, True, "offer-1")
PRODUCT = {"id": 7, "name": "Example product", "status": 1,
           "price_cents": 1500, "factory_price_cents": 1000}


class RuleTests(unittest.TestCase):
    def test_example_config_has_seven_rules(self):
        self.assertEqual(len(sync.load_config(sync.DEFAULT_CONFIG)), 7)

    def test_offer_filtering_and_preferred_margin(self):
        rejected = (
            replace(OFFER, title="Plus 月卡", cost_cents=100),
            replace(OFFER, title="Plus 月卡 无质保", cost_cents=100),
            replace(OFFER, title="Plus 月卡 质保 试用", cost_cents=100),
            replace(OFFER, title="Plus 质保", cost_cents=100),
            replace(OFFER, source="其他平台", cost_cents=100),
            replace(OFFER, in_stock=False, cost_cents=100),
        )
        preferred = replace(OFFER, merchant="AI奥特曼", cost_cents=1050)
        self.assertIsNone(sync.filter_and_pick_best_offer(rejected, RULE))
        self.assertEqual(sync.filter_and_pick_best_offer((*rejected, OFFER, preferred), RULE), preferred)
        too_expensive = replace(preferred, cost_cents=1051)
        self.assertEqual(sync.filter_and_pick_best_offer((OFFER, too_expensive), RULE), OFFER)

    def test_markup_profit_floor_and_yuan_rounding(self):
        precise = replace(RULE, round_to_yuan=False)
        self.assertEqual(sync.compute_target_price_cents(3001, precise), 3322)
        self.assertEqual(sync.compute_target_price_cents(1011, precise), 1211)
        self.assertEqual(sync.compute_target_price_cents(1011, RULE), 1300)

    def test_circuit_breaker_in_both_directions(self):
        for cost in (599, 1401):
            with self.subTest(cost=cost):
                action = sync.evaluate_sync_action(PRODUCT, replace(OFFER, cost_cents=cost), RULE)
                self.assertEqual(action["action"], "skip_spike")
                self.assertEqual(action["offered_cost_cents"], cost)
        action = sync.evaluate_sync_action(PRODUCT, replace(OFFER, cost_cents=1400), RULE)
        self.assertEqual(action["action"], "update")

    def test_delist_out_of_stock_and_relist_when_stock_returns(self):
        self.assertEqual(sync.evaluate_sync_action(PRODUCT, None, RULE),
                         {"action": "delist", "changes": {"status": 0}})
        delisted = dict(PRODUCT, status=0)
        self.assertEqual(sync.evaluate_sync_action(delisted, None, RULE)["action"], "unchanged")
        self.assertEqual(sync.evaluate_sync_action(delisted, OFFER, RULE)["changes"]["status"], 1)

    def test_locked_product_is_skipped(self):
        locked = dict(PRODUCT, is_locked=True)
        for offer in (None, OFFER):
            self.assertEqual(sync.evaluate_sync_action(locked, offer, RULE), {"action": "skip_locked"})


class FeedTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.row = {
            "id": "abc", "source_id": "ldxp-example", "source_name": "Merchant",
            "title": OFFER.title, "currency": "CNY", "price": 10.05, "status": "in_stock",
            "effective_status": "available", "freshness_status": "fresh",
            "stock_count": None, "min_order_quantity": None,
        }
        self.product = {
            "slug": RULE.category_slug, "name": "ChatGPT Plus 正价代充", "platform": "ChatGPT",
            "spec": "正价代充", "top_offers": [self.row], "presets": [],
            "total": 2, "offer_count": 2, "in_stock_count": 1,
            "snapshot_generated_at": self.now.isoformat(),
        }

    def test_fetch_normalizes_public_feed_and_marks_partial_rankings(self):
        fields = {"snapshot_id": "abc", "schema_version": "price-radar.v1",
                  "stale": False, "generated_at": self.now.isoformat()}
        latest = dict(fields, snapshot_url="https://data.priceai.cc/v1/snapshots/abc.json", product_count=1)
        snapshot = dict(fields, products=[self.product])
        with patch.object(sync, "request_json", return_value=latest), \
                patch.object(sync, "cached_snapshot", return_value=snapshot):
            result = sync.fetch_priceai_offers({"Product": RULE})["Product"]
        self.assertFalse(result.complete)
        self.assertEqual(result.offers[0].source, "链动小铺")
        self.assertEqual(result.offers[0].cost_cents, 1005)
        self.assertTrue(result.offers[0].in_stock)

    def test_explicitly_zero_stock_and_unknown_freshness(self):
        self.row["status"] = "out_of_stock"
        self.product["in_stock_count"] = 0
        self.assertTrue(sync.parse_rankings(self.product, self.now).complete)
        self.assertFalse(sync.parse_offer(dict(self.row, status="in_stock", freshness_status=None),
                                          self.now).in_stock)

    def test_fresh_preset_can_supply_a_qualified_offer(self):
        self.row["title"] = "Plus 月卡 无质保"
        preset_offer = dict(self.row, id="preset-offer", title=OFFER.title)
        self.product["presets"] = [
            {"generated_at": self.now.isoformat(), "top_offers": [preset_offer]}
        ]
        result = sync.parse_rankings(self.product, self.now)
        self.assertFalse(result.complete)
        best = sync.filter_and_pick_best_offer(result.offers, RULE)
        self.assertEqual(best.offer_id, "preset-offer")


class ClientTests(unittest.TestCase):
    def test_put_preserves_required_fields_and_omits_other_settings(self):
        data = {"id": "7", "name": PRODUCT["name"], "priceCents": "1500",
                "factoryPriceCents": "1000", "status": 1, "sort": 6,
                "pointsRequired": "21", "categoryId": "9", "cover": "cover.jpg"}
        client = sync.ZCardClient("https://shop.example")
        with patch.object(client, "request", side_effect=[data, dict(data, status=0)]) as request:
            client.update_product(PRODUCT, {"status": 0})
        request.assert_called_with("/products/7", "PUT", {
            "status": 0, "factory_price_cents": 1000, "sort": 6, "points_required": 21,
        })

    def test_apply_detects_product_changed_since_preview(self):
        client = sync.ZCardClient("https://shop.example")
        with patch.object(client, "request", return_value=dict(PRODUCT, is_locked=True)) as request:
            with self.assertRaises(sync.SyncError):
                client.update_product(PRODUCT, {"status": 0})
        request.assert_called_once_with("/products/7")


class CliTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.config = Path(directory.name) / "config.json"
        source = json.loads(sync.DEFAULT_CONFIG.read_text(encoding="utf-8"))
        self.config.write_text(json.dumps({"products": {
            PRODUCT["name"]: next(iter(source["products"].values()))
        }}), encoding="utf-8")

    def invoke(self, flags, offered):
        env = {"ZCARD_BASE_URL": "https://shop.example", "ZCARD_ADMIN_USER": "user",
               "ZCARD_ADMIN_PASS": "test-secret", "ZCARD_SYNC_CONFIG": str(self.config)}
        with patch.dict(os.environ, env), patch.object(sync, "ZCardClient") as client_type, \
                patch.object(sync, "fetch_priceai_offers", return_value={PRODUCT["name"]: offered},
                             side_effect=offered if isinstance(offered, Exception) else None), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            client = client_type.return_value
            client.list_products.return_value = [PRODUCT]
            code = sync.main([*flags, "--json"])
        self.assertNotIn("test-secret", output.getvalue())
        return code, json.loads(output.getvalue()), client

    def test_dry_run_default_and_explicit_apply(self):
        quote = replace(OFFER, title="Plus 月卡 自助 质保")
        offers = sync.OfferSet((quote,), True)
        for flags in ([], ["--dry-run"], ["--apply"]):
            with self.subTest(flags=flags):
                code, result, client = self.invoke(flags, offers)
                self.assertEqual(code, 0)
                decision = result["actions"][0]
                self.assertEqual(decision["action"], "update")
                self.assertEqual(decision["applied"], flags == ["--apply"])
                if flags == ["--apply"]:
                    client.update_product.assert_called_once_with(PRODUCT, decision["changes"])
                else:
                    client.update_product.assert_not_called()

    def test_apply_delists_only_when_availability_is_known(self):
        for complete in (True, False):
            with self.subTest(complete=complete):
                code, result, client = self.invoke(["--apply"], sync.OfferSet((), complete))
                self.assertEqual(code, 0)
                if complete:
                    client.update_product.assert_called_once_with(PRODUCT, {"status": 0})
                else:
                    self.assertEqual(result["alerts"][0]["action"], "skip_incomplete")
                    client.update_product.assert_not_called()

    def test_feed_error_aborts_apply_with_json(self):
        code, result, client = self.invoke(["--apply"], sync.SyncError("PriceAI: stale snapshot"))
        self.assertEqual(code, 1)
        self.assertEqual(result["error"], "PriceAI: stale snapshot")
        client.update_product.assert_not_called()


if __name__ == "__main__":
    unittest.main()
