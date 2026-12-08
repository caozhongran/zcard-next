---
name: priceai-sync
description: "从 PriceAI 同步 zcard-next 商城的上游成本、售价和上下架状态。 Use for WorkBuddy scheduled price and availability checks, dry runs, and authorized catalog updates."
disable-model-invocation: true
---

# PriceAI → zcard-next

## Setup

- Run from the repository root with Python 3.10+ and HTTPS access to the store and PriceAI. The script uses only the Python standard library.
- Set `ZCARD_BASE_URL` to `https://shop.innowave.top` and inject `ZCARD_ADMIN_USER` and `ZCARD_ADMIN_PASS` through the runner's secret store. Use a dedicated account with catalog read/write permissions that supports unattended password login. An interactive CAPTCHA or TOTP challenge stops the run.
- Copy [config.example.json](config.example.json) to a job-specific location and review the exact store product names, sourcing rules and sample margins. Use `--config <path>` or set `ZCARD_SYNC_CONFIG`. The command-line path takes precedence and the bundled example is the default.
- Keep passwords and tokens out of Git, configuration files, prompts, and logs.

## WorkBuddy workflow

```sh
python .agents/skills/priceai-sync/scripts/sync_prices.py --dry-run --json
python .agents/skills/priceai-sync/scripts/sync_prices.py --apply --json
```

Schedule the dry run first. Review the selected offers and proposed changes before enabling apply. Run at intervals of at least five minutes with one instance per store, and avoid overlapping catalog edits. Keep the JSON output and surface entries in `alerts` and any nonzero exit code. Exit code 1 means an operational error. Earlier entries with `applied: true` may already have succeeded. After an error, rerun a dry run against the current store state.

## Rules and safeguards

- `category_slug` is the PriceAI product slug. `priceai_keywords` match the PriceAI catalog name, platform and specification. Each `include_keywords` entry must match the original offer title. Use `|` within an entry for alternatives. Any `exclude_keywords` match rejects the offer. Listed prices and store prices are in CNY.
- The script compares fresh, in-stock, single-unit offers from allowed sources. A preferred merchant wins within 5% of the cheapest qualified offer. The markup is cost × (1 + rate) plus fixed cents, with a minimum profit floor. Yuan rounding rounds up so the floor holds.
- Keep locked products untouched. A cost increase or decrease greater than the configured threshold (40% by default) yields `skip_spike`. Review the quote and stored baseline before taking any action.
- The [PriceAI Price Radar feed](https://priceai.cc/price-radar-api.md) publishes Top 5 offers and any available preset rankings. With a partial ranking, no qualified quote yields `skip_incomplete` unless the feed explicitly reports zero in-stock offers. A fresh, sufficiently complete result can trigger `delist`. A qualified offer can relist a product whose current status is 0 or 2. Review this behavior before enabling apply.
- Network errors, stale snapshots and schema failures stop the run before catalog writes. Missing or ambiguous products generate alerts. Only `--apply` sends product PUTs. This job changes listing status and product-level prices and costs. It does not import stock or edit SKU prices.
