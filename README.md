# vp-sanity-check

Monthly sanity checks on refreshed Vantage Point reports, run per priority the day before that priority's release
(P0 on the 11th for release on the 12th). Two bots, each publishing its own Google Sheets workbook per priority, with a
tab per use case:

- **AI commissions bot** (`/vp-ai-commissions`): the checks computed from the billed client's AI commissions.
- **Sanity bot** (`/vp-sanity`): every other check, plus the agent's review of every site for off-topic articles. **Staging only, read-only**: it connects to the staging
Titan database alone, runs only `find` and `aggregate`, and refuses a connection string that points at a production
database.

The checks and thresholds follow the "Monthly VP release QA plan" doc.

## Run it

In Claude Code, from this folder:

```
/vp-ai-commissions p0
/vp-sanity p0
```

Run them in any order; they don't depend on each other. Each reads the newest "Data Refresh - Advertiser Clients" tab
of the refresh sheet and runs its checks for every use case of the priority. The sanity bot also reviews every site and
the top queries for relevance. Both publish to the
[VP Sanity Checks](https://drive.google.com/drive/folders/1mFXVsuM31j2107s12d1rnd85LFUz1F1L) Drive folder, in the
priority's subfolder (`P0` … `P4`): `<Mon YYYY> - P<N> AI commission checks` and `<Mon YYYY> - P<N> sanity checks`.

## Setup

1. Python 3.9+: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`
2. The staging connection string in the `.env` one folder above this repo (never committed):
   `MONGO_TITAN_STAGING_CONNECTION_STRING`. A read-only user is recommended. Another name: `--staging-env`;
   another file: `--env-file`.

## Checks

| CSV `check` | Bot | What it flags | Threshold |
|---|---|---|---|
| `top_sites_relevance` | sanity | Article of any site in the report (all websites, not only the top) unrelated to the brand, the competitors and the topic, attached to the row (agent). General sites (Wikipedia, Reddit) are kept when the page is relevant | off-topic only |
| `top_queries_relevance` | sanity | Off-topic query that led to an off-topic article (agent); never flagged on its own | led to off-topic article |
| `non_publisher_share` | sanity | Publishers' share of credit moving month over month | ±20 pp |
| `ai_commission_change` | ai | Billed AI commissions vs last month, split into TOTAL / INDEX / SHARES and top publishers | ±30% and ±1,000 |
| `concentration_publisher` | ai | One publisher's share of AI commissions | > 50% |
| `concentration_query` | sanity | One query's share of the client's attributed sessions (proxy for AI) | > 40% |
| `minimum_queries` | sanity | Distinct queries left in the report | < 15 |
| `minimum_sessions` | ai | Client attributed sessions behind the AI commissions | <= 3 |
| `zero_vs_last_click` | ai | Publisher with AI commissions and 0 last-click, or an AI / last-click ratio far above the use case median | 0 last-click, or > 3x median ratio |
| `top_up_rows` | sanity | Any `top_up: true` row | any |
| `repeat_articles` | sanity | Top 20 gap articles also in last month's report | > 50% |
| `gap_analysis_homepage` | sanity | Gap analysis row whose article is a site's homepage (`https://www.cbsnews.com/`, `/en-us/`), not a specific article: the publisher may be relevant, but the row should be removed from the gap analysis. One flag per row, the URL in Article | homepage, not an article |
| `market_share_dominant` | sanity | One competitor's zero-click market share | > 70% |
| `market_share_client_swing` | sanity | Client's own market share vs last month, relative | ±50% |
| `data_missing` | both | No staging report for the period, or a check failed | — |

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

Per bot, one workbook per priority and month in the priority's Drive folder (`<Mon YYYY> - P<N> AI commission checks`,
`<Mon YYYY> - P<N> sanity checks`): a `Summary` tab
(each use case linked, with live counts per Status), then a tab per use case with the columns Check, Finding, Article,
Threshold, Details, Found by, Status, Comments. Status is a dropdown (`TO DO`, `IN PROGRESS`, `FIXED`, `APPROVED`) for
the analysts' review; a re-run of the same month rebuilds the same workbook and keeps the Status and Comments of rows
that are still flagged.

## Develop

`python3 -m unittest -v` runs the logic tests on hand-made reports (no Mongo needed).

The scripts alone, without the agent. Each bot writes to its own folder beside the use cases file
(`runs/2026-11-01-p0/ai/`, `runs/2026-11-01-p0/sanity/`):

```
.venv/bin/python -m vp_sanity.cli --bot ai --use-cases runs/2026-11-01-p0/use_cases.csv --priority 0 --period 2026-11-01
.venv/bin/python -m vp_sanity.cli --bot sanity --use-cases runs/2026-11-01-p0/use_cases.csv --priority 0 --period 2026-11-01
```

The workbook batch from a bot's flags (what the agent sends to Sheets). The sanity bot's final flags include the
agent's relevance rows; the AI bot's `flags.csv` is already final:

```
.venv/bin/python -m vp_sanity.report --bot ai --flags runs/2026-11-01-p0/ai/flags.csv --period 2026-11-01
.venv/bin/python -m vp_sanity.report --bot sanity --flags runs/2026-11-01-p0/sanity/flags_final.csv --period 2026-11-01
```

Which check belongs to which bot is `BOTS` in `vp_sanity/config.py`.
