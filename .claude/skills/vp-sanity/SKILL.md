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
`industry`, `product_keywords` and `competitors` to understand the category. Clients never see the queries, only the
sites and articles credited, so the review is about articles.

**Top sites: flag off-topic articles.** `top_sites` holds the top 20 sites by share of credit, each with its most
credited `articles` (URL, sessions, and the `queries` that led to it). Judge the article, never the site:

- **Keep (never flag)** an article about the client brand, any competitor, or the use case topic, whatever the site.
  General sites are wanted when the page is relevant: a Wikipedia page on a competitor or a product in the category, a
  Reddit thread comparing tools in the category, a YouTube review. Wikipedia, Reddit, YouTube, Quora, news sites,
  marketplaces, social platforms and the client's own domain are never flagged for what they are.
- **Flag** only an article whose subject has no connection to the brand, the competitors or the topic (a Wikipedia
  page on CVs in a design-software use case; a finance page in a fashion use case).
- Not sure, or the page is ambiguous: don't flag. Judge by the URL, and open the page if the URL is unclear.
- An article shown as `<key> (any of N pages)` stands for several pages the queries can't tell apart (YouTube
  `/watch`): don't flag it.

Check `top_sites_relevance`, `threshold` = `off-topic`.

**Top queries: flag a query only if it led to an off-topic article.** A query is flagged if and only if it is itself
off-topic **and** its `articles` (or an off-topic article's `queries`) include an article you flagged above. "Led to" means it gave that article attributed
sessions (at least 1); a query with ~0 sessions on it credited nothing there. Never flag
a query on its own, however odd it looks. Check `top_queries_relevance`, `threshold` = `led to off-topic article`.

Write `flags_final.csv`: every row of `flags.csv` plus one row per flagged site and per flagged query, same columns,
with `source` = `agent`, and:

- sites: `value` = `<site> (<share as %>)`; `article` = its off-topic article URLs, most credited first, one per
  line, at most 5; `details` = one short reason.
- queries: `value` = `"<query>" (<sessions> sessions; <client> <client sessions>)`; `article` = the off-topic
  article URLs it led to, one per line; `details` = one short reason.

Copy `priority`, `use_case_id`, `use_case_name`, `client_name`, `staging_report_id` and `previous_report_id` from the
entry.

## 4. Publish to Google Drive

Before the first Drive or Sheets call, load the `google-workspace` skill. Every report sheet has the columns Check,
Finding, Article, Threshold, Details, Found by, **Status**, **Comments**. Ori and Ayelet use Status (`TO DO`,
`IN PROGRESS`, `FIXED`, `APPROVED`; `config.STATUSES`) and Comments, so never lose what they wrote.

1. **Folders.** "VP Sanity Checks" (`DRIVE_ROOT_FOLDER` in `vp_sanity/config.py`) holds one subfolder per priority;
   their ids are in `DRIVE_PRIORITY_FOLDERS`. If one is missing (search `title = 'P<N>' and parentId = '<root id>'`),
   create it under the root and add its id to `config.py`.
2. **Existing sheets first.** For each use case, search its priority folder for a sheet titled
   `<Mon YYYY> - <dashboard>` (a re-run for the same month). For each one found, read `'Flags'!A:H` and save all
   of them to `runs/<period>-p<N>/keep.json` as `{"<use_case_id>": <the values array>}`.
3. **Build the reports:**

   ```
   .venv/bin/python -m vp_sanity.report --flags runs/<period>-p<N>/flags_final.csv --period <period> [--keep runs/<period>-p<N>/keep.json]
   ```

   It writes `sheets/<use_case_id>.csv` and `sheets/index.json` (sheet title, priority folder, flag count). New rows
   get Status `TO DO`; rows still flagged since the last run keep their Status and Comments. Use cases with no flags
   get a "No flags" row.
4. **Existing sheet:** clear `'Flags'!A2:H` and write the new rows (from the CSV, without its header) with
   `update_values`, so the link stays the same. Never create a second sheet with the same title.
   **New sheet:** Drive `create_file` with `contentMimeType: text/csv`, `parentId` = the priority folder, `title` =
   `sheet_title`, and the CSV as a file reference (`sha256:<hash>:<absolute path>`).
5. **Format** new sheets, and old ones still in an older layout, with one `update_spreadsheet` batch (read the tab's
   `sheetId` first): tab named `Flags`; freeze row 1; bold header with a light fill; wrap with top alignment; column
   widths 190/260/320/170/420/110/130/300 px; a basic filter over A:H; on G2:G1000 a dropdown
   (`setDataValidation`, `ONE_OF_LIST` of the four statuses, strict, `showCustomUi`); conditional fills on G2:G1000:
   `TO DO` light red, `IN PROGRESS` light yellow, `FIXED` light blue, `APPROVED` light green.
6. **Verify:** read `'Flags'!A:H`; the row count must match the entry's flags (or the single "No flags" row), and
   kept statuses and comments must be there.

## 5. Hand back

Reply with: the tab and period used, how many use cases were checked and how many have flags, a short table of flag
counts per check, the use cases that need attention first (data missing, AI change, top-up, off-topic sites or
queries), anything from `summary.json` notes, and a link to the priority folder and to each sheet with flags.
Keep it short; the sheets hold the detail.
