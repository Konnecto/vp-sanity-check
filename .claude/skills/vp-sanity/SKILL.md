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

The client is every use case competitor named in the dashboard name plus the report's client, added together
(the "Rue La La & Gilt" dashboard bills both brands). `summary.json` notes when this differs from the report's client;
if a dashboard name lists brands that are not billed together, tell the user.

It writes `flags.csv`, `relevance_input.json` and `summary.json` in the run folder. Rows with check `data_missing`
are real findings (no staging report, or the check failed): keep them.

## 3. Judge the top sites and queries (your part)

Read `relevance_input.json`. For each entry (one per use case and client), use `use_case_name`, `use_case_context`,
`industry`, `product_keywords` and `competitors` to understand the category, then review:

- `top_sites` (top 20 by share of credit) → check `top_sites_relevance`.
- `top_queries` (top 30 by attributed sessions) → check `top_queries_relevance`.

**Top sites: flag only off-topic sites**, ones with no connection to the use case's topic (a finance site in a
fashion use case; a career-advice site in a design-software use case). Do **not** flag a site for being ambiguous,
for being the client's own domain, or because you are unsure. Reference sites (Wikipedia, Britannica), brand sites,
marketplaces, social platforms and retailers that sell in the category are valid AI Overview sources: never flag
them. Use `threshold` = `off-topic`.

**Top queries: flag only off-topic queries**, ones with no connection to the use case's topic (a query about a
different product that matched a keyword inside another word, such as "ipad" in a fashion use case; "cv" in a
design-software use case). Do **not** flag a query for being ambiguous, navigational, a brand name, or because you
are unsure. Use `threshold` = `off-topic`.

Write `flags_final.csv`: every row of `flags.csv` plus one row per flagged site or query, same columns, with
`source` = `agent`, `value` = the site or query (plus its share or sessions), the `threshold` above, and `details` =
one short reason. Copy `priority`, `use_case_id`, `use_case_name`, `client_name`, `staging_report_id` and `previous_report_id` from the entry.

## 4. Publish to Google Drive

Save the automated rows plus your rows as `runs/<period>-p<N>/flags_final.csv`, then build one report per use case:

```
.venv/bin/python -m vp_sanity.report --flags runs/<period>-p<N>/flags_final.csv --period <period>
```

It writes `runs/<period>-p<N>/sheets/<use_case_id>.csv` and `sheets/index.json` (sheet title, priority folder,
flag count per use case). Use cases with no flags still get a report saying "No flags".

Before the first Drive or Sheets call, load the `google-workspace` skill. Then, for every entry in `index.json`:

1. **Folder.** "VP Sanity Checks" (`DRIVE_ROOT_FOLDER` in `vp_sanity/config.py`) holds one subfolder per priority;
   their ids are in `DRIVE_PRIORITY_FOLDERS`. If a folder is missing (search with
   `title = 'P<N>' and parentId = '<root id>'`), create it under the root and add its id to `config.py`.
2. **Same sheet if it exists.** Search the priority folder for a sheet with exactly the entry's `sheet_title`. If one
   exists (a re-run for the same month), clear its `Flags` tab and write the new rows with `update_values`, so the
   link stays the same. Never create a second sheet with the same title.
3. **Otherwise create it:** Drive `create_file` with `contentMimeType: text/csv`, `parentId` = the priority folder,
   `title` = `sheet_title`, and the CSV as a file reference (`sha256:<hash>:<absolute path>`). Drive converts it.
4. **Format it** with one `update_spreadsheet` batch (read the tab's `sheetId` first): rename the tab to `Flags`,
   freeze row 1, bold the header with a light fill, wrap text with top alignment, column widths
   190/260/170/480/100/100/200/200 px, and a basic filter over columns A:H.
5. **Verify:** read `'Flags'!A:B` and check the row count matches the entry's flags (or the single "No flags" row).

## 5. Hand back

Reply with: the tab and period used, how many use cases were checked and how many have flags, a short table of flag
counts per check, the use cases that need attention first (data missing, AI change, top-up, off-topic sites or
queries), anything from `summary.json` notes, and a link to the priority folder and to each sheet with flags.
Keep it short; the sheets hold the detail.
