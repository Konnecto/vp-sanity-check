# vp-sanity-check

Monthly sanity checks on refreshed Vantage Point reports, run per priority the day before that priority's release
(P0 on the 11th for release on the 12th). It publishes one Google Sheets workbook per priority, with a tab per use case. **Staging only, read-only**: it connects to the staging
Titan database alone, runs only `find` and `aggregate`, and refuses a connection string that points at a production
database.

The checks and thresholds follow the "Monthly VP release QA plan" doc.

## Run it

In Claude Code, from this folder:

```
/vp-sanity p0
```

The agent reads the newest "Data Refresh - Advertiser Clients" tab of the refresh sheet, runs the automated checks,
reviews every site and the top queries for relevance, and publishes one workbook per priority (a tab per use case) to the
[VP Sanity Checks](https://drive.google.com/drive/folders/1mFXVsuM31j2107s12d1rnd85LFUz1F1L) Drive folder, in the
priority's subfolder (`P0` … `P4`), titled `<Mon YYYY> - P<N> sanity checks`.

## Setup

1. Python 3.9+: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`
2. The staging connection string in the `.env` one folder above this repo (never committed):
   `MONGO_TITAN_STAGING_CONNECTION_STRING`. A read-only user is recommended. Another name: `--staging-env`;
   another file: `--env-file`.

## Checks

| CSV `check` | What it flags | Threshold |
|---|---|---|
| `top_sites_relevance` | Article of any site in the report (all websites, not only the top) unrelated to the brand, the competitors and the topic, attached to the row (agent). General sites (Wikipedia, Reddit) are kept when the page is relevant | off-topic only |
| `top_queries_relevance` | Off-topic query that led to an off-topic article (agent); never flagged on its own | led to off-topic article |
| `non_publisher_share` | Publishers' share of credit moving month over month | ±20 pp |
| `ai_commission_change` | Billed AI commissions vs last month, split into TOTAL / INDEX / SHARES and top publishers | ±30% and ±1,000 |
| `concentration_publisher` | One publisher's share of AI commissions | > 50% |
| `concentration_query` | One query's share of the client's attributed sessions (proxy for AI) | > 40% |
| `minimum_queries` | Distinct queries left in the report | < 15 |
| `minimum_sessions` | Client attributed sessions behind the AI commissions | <= 3 |
| `zero_vs_last_click` | Publisher with AI commissions and 0 last-click, or an AI / last-click ratio far above the use case median | 0 last-click, or > 3x median ratio |
| `top_up_rows` | Any `top_up: true` row | any |
| `repeat_articles` | Top 20 gap articles also in last month's report | > 50% |
| `market_share_dominant` | One competitor's zero-click market share | > 70% |
| `market_share_client_swing` | Client's own market share vs last month, relative | ±50% |
| `data_missing` | No staging report for the period, or a check failed | — |

"This month" is the staging report for the period; "last month" is the staging report for the period before.
Both come from staging, so a change made in prod after release (a manual fix, a top-up) is not seen.
AI commissions are computed as Backstage builds the v2 Partnerize payload (`vp_sanity/ai.py`).
**The client** is billed as Backstage bills it: one Partnerize payload per client. A use case with
`multi_client_brands` (e.g. "Rue La La & Gilt") bills each brand in `multi_client_normalization` on its own, so the
client checks (AI change, concentration, sessions, AI vs last-click, client market share) run per brand and their
findings start with the brand name; the brands' AI is never added. `BILLED_CLIENTS` in `vp_sanity/config.py` limits
a use case to some brands ("Rue La La & Gilt": Rue La La only). Report-wide checks run once. Thresholds live in
`vp_sanity/config.py`.

## Reports

One workbook per priority and month in the priority's Drive folder, `<Mon YYYY> - P<N> sanity checks`: a `Summary` tab
(each use case linked, with live counts per Status), then a tab per use case with the columns Check, Finding, Article,
Threshold, Details, Found by, Status, Comments. Status is a dropdown (`TO DO`, `IN PROGRESS`, `FIXED`, `APPROVED`) for
the analysts' review; a re-run of the same month rebuilds the same workbook and keeps the Status and Comments of rows
that are still flagged.

## Develop

`python3 -m unittest -v` runs the logic tests on hand-made reports (no Mongo needed).

The workbook batch from a run's flags (what the agent sends to Sheets):

```
.venv/bin/python -m vp_sanity.report --flags runs/2026-11-01-p0/flags_final.csv --period 2026-11-01
```

The script alone, without the agent's relevance review:

```
.venv/bin/python -m vp_sanity.cli --use-cases runs/2026-11-01-p0/use_cases.csv --priority 0 --period 2026-11-01
```
