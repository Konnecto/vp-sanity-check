---
name: vp-sanity
description: Run the monthly Vantage Point sanity checks (everything except AI commissions) for one priority (e.g. "/vp-sanity p0") the day before that priority's release, review every site for off-topic articles, and publish one workbook per priority (a tab per use case) to Google Drive. The AI commission checks are a separate bot, /vp-ai-commissions. Reads staging Mongo only; never touches production.
---

# VP monthly sanity check

This is the **sanity bot**: every check from the "Monthly VP release QA plan" doc except the AI commission checks,
plus your review of the sites and queries, for the use cases of one priority. The AI commission checks (AI change,
publisher concentration, minimum sessions, zero-click vs last-click) belong to the AI commissions bot,
`/vp-ai-commissions`, which publishes its own workbook. Don't run them here. Nothing here writes to Mongo or to the sheet, and nothing reads production: staging only.

The argument is the priority: `p0`, `p1`, … or `0`, `1`, … Optional second argument: the report period label
(`2026-11-01`). Without it, the period is last month.

All paths below are relative to this repository's root (the folder holding `vp_sanity/`).

## 1. Get the use cases from the refresh sheet

- Spreadsheet `1FpmZiNDSosTtAILnraL4wwkw_b0HPxhCv9BxIDQXl7I` ("Dashboards - Refresh Management").
- List its tabs and take the newest one named `<Mon>'<YY> Data Refresh - Advertiser Clients` (newest by the month
  in the name). Tell the user which tab you used.
- Read columns `Dashboard`, `Use case ID`, `Type`, `Prio`, `Deadline`, `Notes / Key comments`. Keep the rows whose
  `Prio` equals the priority number. Check every type (client, CS, sales, AI commissioning, copies).
- Write them to `runs/<period>-p<N>/use_cases.csv` (shared with the AI commissions bot; overwrite it) with the header
  `use_case_id,dashboard,priority,type,deadline,notes` (quote fields; notes can hold commas).
- No matching rows → stop and tell the user.

## 2. Run the automated checks

First run only: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`.

```
.venv/bin/python -m vp_sanity.cli --bot sanity --use-cases runs/<period>-p<N>/use_cases.csv --priority <N> [--period <period>]
```

It reads `MONGO_TITAN_STAGING_CONNECTION_STRING` from the `.env` one folder above this repository and compares this
month's staging report with last month's staging report. Never print, log or echo the value. If it is missing,
stop and ask the user to add it. Never connect to production, never use any other connection string from that
`.env`, and never query Mongo outside this script.

The client checks (query concentration, the client's market share swing) run once per billed brand, as Backstage
bills them. A use case with `multi_client_brands` checks each brand of `multi_client_normalization` separately; its
flags read `<brand>: …`. `BILLED_CLIENTS` in `vp_sanity/config.py` limits a use case to some brands (Rue La La & Gilt:
Rue La La only). Report-wide checks run once. `summary.json` notes the billed brands.

It writes `flags.csv`, `relevance_input.json` and `summary.json` in `runs/<period>-p<N>/sanity/` (the bot's folder;
every path below is in it). Rows with check `gap_analysis_homepage` are gap analysis rows whose article is a homepage, not an article
("Irrelevant articles in gap analysis" in QA): the row should be removed from the gap analysis. Rows with check `data_missing`
are real findings (no staging report, or the check failed): keep them.

## 3. Judge the sites and top queries (your part)

Read `relevance_input.json`. For each entry (one per use case and client), use `use_case_name`, `use_case_context`,
`industry`, `product_keywords` and `competitors` to understand the category. Clients never see the queries, only the
sites and articles credited, so the review is about articles.

**Sites: flag off-topic articles.** `sites` holds every site in the report (what the Benchmark's "All websites" tab
shows, often 300–600), ranked by share of credit (`rank`), each with its most credited `articles` (URL, sessions, and
the `queries` that led to it). Review all of them, not only the top ones: off-topic pages usually sit far down the
list with a tiny share (school or bank holiday dates, council pages, IMDb, job boards). Work one entry at a time, and
read the URLs of every site; open a page only when the URL is unclear. Judge the article, never the site:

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

Before the first Drive or Sheets call, load the `google-workspace` skill.

Each priority gets **one sanity workbook per month** in its Drive folder, titled `<Mon YYYY> - P<N> sanity checks`
(the AI commissions bot's workbook, `… AI commission checks`, sits beside it; never touch it here): a
`Summary` tab (each use case linked to its tab, with live counts of flags per Status), then one tab per use case
named after its dashboard. Each use case tab has the columns Check, Finding, Article, Threshold, Details, Found by,
**Status**, **Comments**. Ori and Ayelet use Status (`TO DO`, `IN PROGRESS`, `FIXED`, `APPROVED`) and Comments, so
never lose what they wrote.

1. **Folder.** "VP Sanity Checks" (`DRIVE_ROOT_FOLDER` in `vp_sanity/config.py`) holds one subfolder per priority
   (`DRIVE_PRIORITY_FOLDERS`). If one is missing (search `title = 'P<N>' and parentId = '<root id>'`), create it under
   the root and add its id to `config.py`.
2. **Find or create the workbook.** Search the priority folder for a spreadsheet with exactly the workbook title.
   - Not there: Drive `create_file` with `contentMimeType: application/vnd.google-apps.spreadsheet`,
     `parentId` = the folder, `title` = the workbook title (no content).
   - There (a re-run for the same month): read every use case tab's `A:H` with `get_values` and save them to
     `runs/<period>-p<N>/sanity/keep.json` as `{"<tab title>": <values array>}`.
   - Either way, read its tabs with `get_spreadsheet` (`fields: ["sheets.properties"]`) and note **every** `sheetId`.
3. **Build the batch:**

   ```
   .venv/bin/python -m vp_sanity.report --bot sanity --flags runs/<period>-p<N>/sanity/flags_final.csv \
       --period <period> --existing-sheet-ids <all sheetIds, comma-separated> [--keep runs/<period>-p<N>/sanity/keep.json]
   ```

   It writes `sheets/P<N>.batch.json` (and `sheets/workbooks.json`). New rows get Status `TO DO`; rows still flagged
   since the last run keep their Status and Comments. Use cases with no flags get a "No flags" row.
4. **Apply it** with one `update_spreadsheet` call whose `requests` is the content of `P<N>.batch.json`, unchanged.
   It adds the Summary and the use case tabs with their values, formatting, Status dropdown and colours, then deletes
   the old tabs, so the file and its link stay the same. Never create a second workbook with the same title.
5. **Verify:** `get_spreadsheet` shows `Summary` plus one tab per use case; read `'Summary'!A:G` (the counts must
   match each tab's flags) and spot-check one use case tab.

## 5. Hand back

Reply with: the tab and period used, how many use cases were checked and how many have flags, a short table of flag
counts per check, the use cases that need attention first (data missing, top-up, off-topic sites or queries,
gap analysis homepages to remove), anything from `summary.json` notes, and a link to the priority's workbook.
Keep it short; the sheets hold the detail.
