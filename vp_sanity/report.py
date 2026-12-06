"""Split a run's final flags into one report file per use case, ready to upload as a Google Sheet.

    python -m vp_sanity.report --flags runs/2026-11-01-p0/flags.csv --period 2026-11-01

Writes runs/.../sheets/<use_case_id>.csv plus sheets/index.json, which lists each file with the Google Sheet title
to give it and the priority folder (P0, P1, …) it belongs in.

Every row gets a Status (config.STATUSES, new rows start as "TO DO") and an empty Comments cell. On a re-run, pass
--keep with a JSON file of the published sheets' current values ({"<use_case_id>": [[header...], [row...], ...]}):
rows that are still flagged keep the Status and Comments Ori and Ayelet already set.
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional

from . import config

CHECK_LABELS = {
    config.TOP_SITES: "Top sites relevance",
    config.TOP_QUERIES: "Top queries relevance",
    config.NON_PUBLISHER_SHARE: "Non-publisher share of credit",
    config.AI_CHANGE: "AI commission change",
    config.CONCENTRATION_QUERY: "Concentration: one query",
    config.CONCENTRATION_PUBLISHER: "Concentration: one publisher",
    config.MIN_QUERIES: "Minimum queries",
    config.MIN_SESSIONS: "Minimum sessions",
    config.ZERO_VS_LAST_CLICK: "Zero-click vs last-click",
    config.TOP_UP: "Top-up rows",
    config.REPEAT_ARTICLES: "Repeat articles",
    config.MARKET_SHARE_DOMINANT: "Market share: dominant competitor",
    config.MARKET_SHARE_CLIENT_SWING: "Market share: client swing",
    config.DATA_MISSING: "Data missing",
}
# The order checks appear in a report: data problems first, then money, then content.
CHECK_ORDER = [
    config.DATA_MISSING,
    config.AI_CHANGE,
    config.TOP_UP,
    config.ZERO_VS_LAST_CLICK,
    config.NON_PUBLISHER_SHARE,
    config.CONCENTRATION_PUBLISHER,
    config.CONCENTRATION_QUERY,
    config.MIN_QUERIES,
    config.MIN_SESSIONS,
    config.TOP_SITES,
    config.TOP_QUERIES,
    config.MARKET_SHARE_DOMINANT,
    config.MARKET_SHARE_CLIENT_SWING,
    config.REPEAT_ARTICLES,
]
HEADER = ["Check", "Finding", "Article", "Threshold", "Details", "Found by", "Status", "Comments"]
STATUS_COLUMN = HEADER.index("Status")


def _row_keys(check: str, finding: str, article: str) -> List[tuple]:
    """Ways to recognise the same flag in last run's sheet: exact, then by the subject before ':' or '(' (the
    publisher, site or query, whose numbers may have moved), then by article."""
    subject = finding.split(":")[0].split("(")[0].strip()
    keys = [(check, finding), (check, "subject", subject)]
    if article:
        keys.append((check, "article", article))
    return keys


def kept_review(previous_rows: List[List[str]]) -> Dict[tuple, tuple]:
    """(Status, Comments) by row key, from a published sheet's values (header row first)."""
    if not previous_rows:
        return {}
    header = previous_rows[0]
    column = {name: header.index(name) for name in ("Check", "Finding", "Article", "Status", "Comments") if name in header}
    if "Check" not in column or "Finding" not in column or "Status" not in column:
        return {}

    def cell(row: List[str], name: str) -> str:
        index = column.get(name)
        return row[index] if index is not None and index < len(row) else ""

    kept: Dict[tuple, tuple] = {}
    for row in previous_rows[1:]:
        review = (cell(row, "Status"), cell(row, "Comments"))
        if review == ("", "") or cell(row, "Check") == "No flags":
            continue
        for key in _row_keys(cell(row, "Check"), cell(row, "Finding"), cell(row, "Article")):
            kept.setdefault(key, review)
    return kept


def sheet_title(period: str, use_case_name: str) -> str:
    month = date(int(period[:4]), int(period[5:7]), 1).strftime("%b %Y")
    return f"{month} - {use_case_name}"


def priority_folder(priority: str) -> str:
    priority = (priority or "").strip()
    return f"P{priority}" if priority else "No priority"


def build_reports(
    flags: List[Dict[str, str]],
    use_cases: List[Dict[str, str]],
    period: str,
    out_dir: Path,
    previous: Optional[Dict[str, List[List[str]]]] = None,
) -> List[Dict]:
    out_dir.mkdir(parents=True, exist_ok=True)
    by_case: Dict[str, List[Dict[str, str]]] = {}
    for row in flags:
        by_case.setdefault(row["use_case_id"], []).append(row)
    order = {check: index for index, check in enumerate(CHECK_ORDER)}
    index = []
    for meta in use_cases:
        use_case_id = meta["use_case_id"].strip()
        name = meta.get("dashboard") or use_case_id
        rows = sorted(by_case.get(use_case_id, []), key=lambda row: (order.get(row["check"], 99), row["value"]))
        kept = kept_review((previous or {}).get(use_case_id, []))
        path = out_dir / f"{use_case_id}.csv"
        with path.open("w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(HEADER)
            if not rows:
                writer.writerow(["No flags", "Every check passed", "", "", "", "", "", ""])
            for row in rows:
                check = CHECK_LABELS.get(row["check"], row["check"])
                article = row.get("article", "")
                status, comments = config.STATUSES[0], ""
                for key in _row_keys(check, row["value"], article):
                    if key in kept:
                        status, comments = kept[key]
                        break
                writer.writerow(
                    [
                        check,
                        row["value"],
                        article,
                        row["threshold"],
                        row["details"],
                        "Agent review" if row.get("source") == "agent" else "Automated",
                        status,
                        comments,
                    ]
                )
        index.append(
            {
                "use_case_id": use_case_id,
                "use_case_name": name,
                "priority_folder": priority_folder(meta.get("priority", "")),
                "sheet_title": sheet_title(period, name),
                "file": str(path),
                "flags": len(rows),
            }
        )
    (out_dir / "index.json").write_text(json.dumps(index, indent=2))
    return index


def main() -> int:
    parser = argparse.ArgumentParser(description="One report file per use case from a run's flags.")
    parser.add_argument("--flags", required=True, type=Path, help="The run's final flags CSV (automated + agent rows).")
    parser.add_argument("--use-cases", type=Path, default=None, help="Default: use_cases.csv beside the flags file.")
    parser.add_argument("--period", required=True, help="Report period label, e.g. 2026-11-01.")
    parser.add_argument("--out-dir", type=Path, default=None, help="Default: a sheets/ folder beside the flags file.")
    parser.add_argument(
        "--keep",
        type=Path,
        default=None,
        help='JSON {"<use_case_id>": [[header], [row], ...]} of the published sheets, to keep Status and Comments.',
    )
    args = parser.parse_args()
    use_cases_path = args.use_cases or args.flags.parent / "use_cases.csv"
    with args.flags.open(newline="") as handle:
        flags = list(csv.DictReader(handle))
    with use_cases_path.open(newline="") as handle:
        use_cases = [row for row in csv.DictReader(handle) if (row.get("use_case_id") or "").strip()]
    previous = json.loads(args.keep.read_text()) if args.keep else None
    index = build_reports(flags, use_cases, args.period, args.out_dir or args.flags.parent / "sheets", previous)
    for entry in index:
        print(f"{entry['priority_folder']} | {entry['sheet_title']} | {entry['flags']} flags")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
