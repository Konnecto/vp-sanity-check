---
name: vp-ai-commissions
description: Run the monthly Vantage Point AI commission checks for one priority (e.g. "/vp-ai-commissions p0") the day before that priority's release, and publish one workbook per priority (a tab per use case) to Google Drive. Only the AI commission checks; every other check is the sanity bot, /vp-sanity. Reads staging Mongo only; never touches production.
---

# VP monthly AI commission checks

This is the **AI commissions bot**: the checks computed from each billed client's AI commissions, for every use case
of one priority. Everything else (off-topic articles and queries, non-publisher share, minimum queries, top-up,
repeat articles, market share, query concentration) belongs to the sanity bot, `/vp-sanity`, which publishes its own
workbook. Nothing here writes to Mongo or to the refresh sheet, and nothing reads production: staging only.

| Check | Flags |
|---|---|
| `ai_commission_change` | Billed AI commissions vs last month, split into TOTAL / INDEX / SHARES and the top publishers behind it |
| `concentration_publisher` | One publisher earns more than half the client's AI commissions |
| `minimum_sessions` | The client's AI commissions rest on 3 attributed sessions or fewer |
| `zero_vs_last_click` | A billed publisher with AI commissions and 0 last-click, or an AI / last-click ratio far above the use case median |
| `data_missing` | No staging report for the period, or the check failed |

The argument is the priority: `p0`, `p1`, … or `0`, `1`, … Optional second argument: the report period label
(`2026-11-01`). Without it, the period is last month.

All paths below are relative to this repository's root (the folder holding `vp_sanity/`).

## 1. Get the use cases from the refresh sheet

- Spreadsheet `1FpmZiNDSosTtAILnraL4wwkw_b0HPxhCv9BxIDQXl7I` ("Dashboards - Refresh Management").
- List its tabs and take the newest one named `<Mon>'<YY> Data Refresh - Advertiser Clients` (newest by the month
  in the name). Tell the user which tab you used.
- Read columns `Dashboard`, `Use case ID`, `Type`, `Prio`, `Deadline`, `Notes / Key comments`. Keep the rows whose
  `Prio` equals the priority number. Check every type (client, CS, sales, AI commissioning, copies).
- Write them to `runs/<period>-p<N>/use_cases.csv` (shared with the sanity bot; overwrite it) with the header
  `use_case_id,dashboard,priority,type,deadline,notes` (quote fields; notes can hold commas).
- No matching rows → stop and tell the user.

## 2. Run the checks

First run only: `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`.

```
.venv/bin/python -m vp_sanity.cli --bot ai --use-cases runs/<period>-p<N>/use_cases.csv --priority <N> [--period <period>]
```

It reads `MONGO_TITAN_STAGING_CONNECTION_STRING` from the `.env` one folder above this repository and compares this
month's staging report with last month's staging report. Never print, log or echo the value. If it is missing,
stop and ask the user to add it. Never connect to production, never use any other connection string from that
`.env`, and never query Mongo outside this script.

AI commissions are computed as Backstage builds the v2 Partnerize payload: one payload per client, so the checks run
once per billed brand. A use case with `multi_client_brands` bills each brand of `multi_client_normalization`
separately ("Rue La La & Gilt": Gilt and Rue La La, never added); its flags read `<brand>: …`. `BILLED_CLIENTS` in
`vp_sanity/config.py` limits a use case to some brands (Rue La La & Gilt: Rue La La only). Periods before
`V2_FROM_PERIOD` get no AI checks (noted in `summary.json`).

It writes `flags.csv` and `summary.json` in `runs/<period>-p<N>/ai/` (the bot's folder; every path below is in it).
Rows with check `data_missing` are real findings: keep them. There is no agent review in this bot: `flags.csv` is
the final list.

## 3. Publish to Google Drive

Before the first Drive or Sheets call, load the `google-workspace` skill.

Each priority gets **one AI commissions workbook per month** in its Drive folder, titled
`<Mon YYYY> - P<N> AI commission checks`, beside the sanity bot's `… sanity checks` workbook (never touch that one
here): a `Summary` tab (each use case linked to its tab, with live counts of flags per Status), then one tab per use
case named after its dashboard. Each use case tab has the columns Check, Finding, Article, Threshold, Details,
Found by, **Status**, **Comments**. Ori and Ayelet use Status (`TO DO`, `IN PROGRESS`, `FIXED`, `APPROVED`) and
Comments, so never lose what they wrote.

1. **Folder.** "VP Sanity Checks" (`DRIVE_ROOT_FOLDER` in `vp_sanity/config.py`) holds one subfolder per priority
   (`DRIVE_PRIORITY_FOLDERS`). If one is missing (search `title = 'P<N>' and parentId = '<root id>'`), create it under
   the root and add its id to `config.py`.
2. **Find or create the workbook.** Search the priority folder for a spreadsheet with exactly the workbook title.
   - Not there: Drive `create_file` with `contentMimeType: application/vnd.google-apps.spreadsheet`,
     `parentId` = the folder, `title` = the workbook title (no content).
   - There (a re-run for the same month): read every use case tab's `A:H` with `get_values` and save them to
     `runs/<period>-p<N>/ai/keep.json` as `{"<tab title>": <values array>}`.
   - Either way, read its tabs with `get_spreadsheet` (`fields: ["sheets.properties"]`) and note **every** `sheetId`.
3. **Build the batch:**

   ```
   .venv/bin/python -m vp_sanity.report --bot ai --flags runs/<period>-p<N>/ai/flags.csv --period <period> \
       --existing-sheet-ids <all sheetIds, comma-separated> [--keep runs/<period>-p<N>/ai/keep.json]
   ```

   It writes `ai/sheets/P<N>.batch.json` (and `ai/sheets/workbooks.json`). New rows get Status `TO DO`; rows still
   flagged since the last run keep their Status and Comments. Use cases with no flags get a "No flags" row.
4. **Apply it** with one `update_spreadsheet` call whose `requests` is the content of `P<N>.batch.json`, unchanged.
   It adds the Summary and the use case tabs, then deletes the old tabs, so the file and its link stay the same.
   Never create a second workbook with the same title.
5. **Verify:** `get_spreadsheet` shows `Summary` plus one tab per use case; read `'Summary'!A:G` (the counts must
   match each tab's flags) and spot-check one use case tab.

## 4. Hand back

Reply with: the tab and period used, how many use cases were checked and how many have flags, a short table of flag
counts per check, the use cases that need attention first (data missing, big AI changes and which factor drove
them, publishers with AI and 0 last-click), anything from `summary.json` notes, and a link to the workbook.
Keep it short; the sheet holds the detail.
