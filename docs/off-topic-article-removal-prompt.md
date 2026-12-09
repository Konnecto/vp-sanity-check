# Automate removal of off-topic articles from Vantage Point reports

## Context

Every month, before each priority's VP release, the sanity check (`vp-sanity-check` repo) reviews the top 50 sites of
every use case's staging report. An article whose subject has nothing to do with the client, its competitors or the
use case topic is flagged as **off-topic**. An example is a Wikipedia page on Baudelaire's *Les Fleurs du mal*,
credited to the query "fleur du mal" in a fashion use case where Fleur du Mal is a lingerie brand.

Today the flag only goes into the priority's Google Sheets workbook. The task is to automate what happens next.

## The rule

| Priority | What happens to an off-topic article |
|---|---|
| **P0, P1** | Flag only. The report is never changed (today's behaviour). |
| **P2, P3, P4** | Remove the article from the staging report and recalculate every metric that depends on it, then produce a before/after PDF. |

The priority comes from the use case's row in the monthly refresh sheet (column `Prio`). It is also in the flags CSV.

## Input

The sanity check writes `runs/<period>-p<N>/flags_final.csv`. The rows to act on have:

- `check` = `top_sites_relevance` (`top_queries_relevance` rows are informational only)
- `priority` in 2, 3, 4
- `use_case_id` and `staging_report_id`: the report to change (collection `clickless_affiliation_index_reports`)
- `article`: the article URLs to remove, one per line

The removal list also covers other cited articles **on the same queries** that are about the same off-topic subject.
The example below also removed a Reddit thread and a Goodreads page about Baudelaire that were not among the flagged articles.
The sanity check will emit that full list, so treat the URLs you receive as the complete list. Never decide
relevance in the backend.

## Algorithm

For each report, using every URL to remove:

1. **Back up** the whole report document as it is now, outside the database, keyed by report id and timestamp.
2. **Remove the citations.** In `url_competitor_clickless_affiliations_per_query`, delete every `results[]` entry whose
   `url` is in the list. Match URLs after normalising them: lower-case host, no `www.`, no query string or fragment
   (for example `?googsrc=ai-uk`), no trailing slash.
3. **Redistribute within the query.** For each affected query, multiply the `attributed_sessions` of the remaining
   results by `query_total / remaining_total`, so the query keeps its total sessions. Do not move sessions across
   queries.
   - If nothing remains on a query, drop its sessions and list the query in the PDF as "lost".
   - Top-up results (`top_up: true`) are scaled like the others.
4. **Rebuild everything derived from the per-query results.** Use the same functions the VP pipeline uses to build
   them, and do not re-implement the formulas. The fields are:
   - `affiliate_competitor_clickless_affiliations_per_query` (per query, affiliate and competitor)
   - `soft_affiliation_table`: `soft_affiliation_share`, `soft_affiliation_share_of_affiliates`, `articles`. Drop a
     publisher with no articles left.
   - `competitor_affiliation_share`: `soft_affiliation_share` and `soft_affiliation_share_publishers_only`
   - `competitor_affiliation_per_affiliate`
   - `competitor_affiliation_share_by_period`: the entry for the report's own period only. Leave
     `competitor_affiliation_share_by_period_original` and the other periods untouched.
   - `soft_affiliation_index`, `soft_affiliation_publisher_index`, `soft_affiliation_index_legacy`
   - `affiliate_top_queries`, `top_publishers_by_citation_share`, `advertiser_queries_and_articles`
   - `citation_gap_analysis`: remove the rows whose `article` was removed
   - Leave `hard_affiliation_*` fields, `gemini_query_scores` and anything not derived from citations unchanged.
5. **Check, then write.** Write only if every check below passes. Replace the document in one operation, conditional
   on `updated_at` still matching what you read, so a concurrent edit is never overwritten. Then set `updated_at`.
6. **Record the change** on the report in an audit array, `manual_article_removals`, with one entry per run: the
   URLs, the queries, sessions moved, the time, the trigger (`vp-sanity-check`), and the backup's location.
   - A re-run with the same URLs must be a no-op.

## Checks (all must pass, or nothing is written)

- Publisher shares add up to 100% (`soft_affiliation_table.soft_affiliation_share`).
- Competitor shares add up to 100% for all sites, and for publishers only.
- Every affected query keeps its total `attributed_sessions` (to 1e-9), unless it is listed as lost.
- None of the removed URLs appears anywhere in the report: per-query results, table articles, gap analysis,
  `advertiser_queries_and_articles`.
- Queries without a removed URL are unchanged.
- No negative or non-finite values.

## Safety

- **Staging only.** Refuse a connection string that points at a production database. Read and write with a separate
  write-enabled staging user; the sanity check itself stays read-only.
- **Timing:** run after the sanity check flags the use case and before its release.
- **After the change:** re-run the sanity check for that use case, so the workbook and the AI commission checks
  reflect the updated report. The Partnerize payload is built from the updated report.
- **Dry run** (default): compute everything and produce the PDF without writing. Writing needs an explicit flag.

## Output: before/after PDF

Produce one PDF per report. Put it in the priority's folder in the "VP Sanity Checks" Drive folder, next to that
month's workbook, and add its link to the flag's Comments cell in the workbook.

Title it "Off-topic articles removed from the Vantage Point report". The header line holds the use case name, the
period, the report id and "staging", followed by two sentences: what was removed, and how its sessions were
redistributed. Then these sections:

1. **Articles removed:** article URL, publisher, query, attributed sessions, share of the query.
2. **Affected queries:** query, total sessions, sessions removed, sites cited before → after, the factor the other
   sites were scaled by, and the lost queries if any.
3. **Headline numbers, before / after / change:**
   - zero-click index (`soft_affiliation_index`)
   - publisher index (`soft_affiliation_publisher_index`)
   - total AI-attributed sessions
   - number of publishers in the report
   - citation gap analysis rows
4. **Competitor shares:** per competitor, before / after / change for all sites and for publishers only. If the
   publishers-only shares did not move, say why (no affiliate was cited on the affected queries).
5. **Billed AI commissions:** per billed client, before / after, total and per publisher. Compute them as Backstage
   builds the v2 Partnerize payload (see `vp_sanity/ai.py` in `vp-sanity-check`).
6. **Publishers whose share changed:** publisher, affiliate yes/no, share before / after / change, articles
   before → after. List those that changed by 0.005 pp or more, largest first, and say that the rest moved by less.
7. **Checks:** the result of every check above, and where the backup is kept.

Keep the style of the attached example: plain tables, changes in pp, gains in green and losses in red.

## Acceptance test

Rue La La & Gilt, period 2026-11, staging report `6b186a61901f070d24ce9567`, removing:

- `https://www.facebook.com/fb-answers/baudelaire-evil-flowers/` (fleur du mal)
- `https://www.reddit.com/r/Poetry/comments/7dsn2z/help_i_dont_understand_les_fleurs_du_mal/` (fleur du mal)
- `https://en.wikipedia.org/wiki/Les_Fleurs_du_mal` (fleur du mal)
- `https://www.goodreads.com/book/show/203220.Les_Fleurs_du_Mal` (fleur du mal)
- `https://en.wikipedia.org/wiki/Billionaire_Boys_Club_(2018_film)` (billionaire boys club)

Expected results, from the attached example PDF:

- Scale factors: ×1.2174 on "fleur du mal" (22 → 18 sites) and ×1.2512 on "billionaire boys club" (6 → 5 sites).
- Zero-click index: 6.6178 → 6.6148. Publisher index: unchanged at 0.2220.
- Total AI-attributed sessions: 722.46 → 722.13.
- Publishers: 372 → 371 (goodreads drops out).
- Citation gap rows: unchanged at 95.
- Nordstrom Rack's share (all sites): 80.20% → 80.21%. Publishers-only shares: unchanged.
- wikipedia: 14.675% → 14.570%, 27 → 25 articles.

This removal was already applied to the staging report on 2026-12-09, which now shows the "after" values. Run the
test against the pre-change backup, or against a copy of the report that has those five URLs restored. Do not run it
against the live staging document.

Then run the same five URLs a second time and confirm the result is a no-op. Finally, run a P0/P1 use case and
confirm nothing is written.
