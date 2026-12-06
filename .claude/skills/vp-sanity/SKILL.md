---
name: vp-sanity
description: Run the monthly Vantage Point sanity checks for one priority (e.g. "/vp-sanity p0") the day before that priority's release, and return a CSV of flagged use cases. Reads staging Mongo only; never touches production.
---

# VP monthly sanity check

Run every check from the "Monthly VP release QA plan" doc for the use cases of one priority, and hand back one CSV
with a row per flag. Nothing here writes to Mongo or to the sheet, and nothing reads production: staging only.

The argument is the priority: `p0`, `p1`, … or `0`, `1`, … Optional second argument: the report period label
(`2026-11-01`). Without it, the period is last month.

All paths below are relative to this repository's root (the folder holding `vp_sanity/`).

## 1. Get the use cases from the refresh sheet

- Spreadsheet `1FpmZiNDSosTtAILnraL4wwkw_b0HPxhCv9BxIDQXl7I` ("Dashboards - Refresh Management").
- List its tabs and take the newest one named `<Mon>'<YY> Data Refresh - Advertiser Clients` (newest by the month
  in the name). Tell the user which tab you used.
- Read columns `Dashboard`, `Use case ID`, `Type`, `Prio`, `Deadline`, `Notes / Key comments`. Keep the rows whose
  `Prio` equals the priority number. Check every type (client, CS, sales, AI commissioning, copies).
- Write them to `runs/<period>-p<N>/use_cases.csv` with the header
  `use_case_id,dashboard,priority,type,deadline,notes` (quote fields; notes can hold commas).
- No matching rows → stop and tell the user.

## 2. Run the automated checks

First run only: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`.

```
.venv/bin/python -m vp_sanity.cli --use-cases runs/<period>-p<N>/use_cases.csv --priority <N> [--period <period>]
```

It reads `MONGO_TITAN_STAGING_CONNECTION_STRING` from the `.env` one folder above this repository and compares this
month's staging report with last month's staging report. Never print, log or echo the value. If it is missing,
stop and ask the user to add it. Never connect to production, never use any other connection string from that
`.env`, and never query Mongo outside this script.

It writes `flags.csv`, `relevance_input.json` and `summary.json` in the run folder. Rows with check `data_missing`
are real findings (no staging report, or the check failed): keep them.

## 3. Judge the top sites and queries (your part)

Read `relevance_input.json`. For each entry (one per use case and client), use `use_case_name`, `use_case_context`,
`industry`, `product_keywords` and `competitors` to understand the category, then review:

- `top_sites` (top 20 by share of credit) → check `top_sites_relevance`.
- `top_queries` (top 30 by attributed sessions) → check `top_queries_relevance`.

Flag a site or query only when it is:

- **Off-topic:** unrelated to the category (a finance site in a fashion use case; a query about a different product
  that matched a keyword inside another word, such as "ipad" in a fashion use case).
- **Ambiguous:** a brand or product word with a common other meaning, where the query may not be about the category
  ("monsoon" the weather, "canada goose" the bird).
- **The client's own domain** taking credit: flag it, with "check: may be valid" in details.

Do **not** flag reference sites (Wikipedia, Britannica), brand sites, marketplaces or retailers that sell in the
category: they are valid AI Overview sources. When unsure, flag and say so in details.

Append one row per flagged site or query to `flags.csv`, same columns, with `source` = `agent`, `value` = the site
or query (plus its share or sessions), `threshold` = `off-topic, ambiguous or own domain`, `details` = one short
reason. Copy `priority`, `use_case_id`, `use_case_name`, `client_name`, `staging_report_id` and `previous_report_id` from the entry.

## 4. Hand back

- Sort `flags.csv` by `use_case_name`, then `check`, and save it as `runs/<period>-p<N>/vp-sanity-<period>-p<N>.csv`.
  Copy that file to `~/Downloads/`.
- Reply with: the tab and period used, how many use cases were checked, how many have flags, a short table of
  flag counts per check, the use cases with the most flags, anything from `summary.json` notes (missing
  last-month report, failed checks), and the CSV path. Keep it short; the CSV holds the detail.
