"""Turn one bot's final flags into one Google Sheets workbook per priority: a Summary tab, then one tab per use case.

    python -m vp_sanity.report --bot sanity --flags runs/2026-11-01-p0/sanity/flags_final.csv --period 2026-11-01 \\
        [--existing-sheet-ids 0,1234] [--keep runs/2026-11-01-p0/sanity/keep.json]
    python -m vp_sanity.report --bot ai --flags runs/2026-11-01-p0/ai/flags.csv --period 2026-11-01 ...

Each bot has its own workbook, "<Mon YYYY> - P<N> <config.BOTS[bot]['workbook']>", in the same priority folder.

Writes, beside the flags file, sheets/<priority>.batch.json: the complete `requests` list for one Sheets
batchUpdate that builds the workbook (adds every tab with its values, formatting and Status dropdown, and deletes the
tabs listed in --existing-sheet-ids), plus sheets/workbooks.json describing each workbook (title, Drive folder, tabs).
One call rebuilds the whole workbook, so a re-run keeps the same file and link.

Every flag row gets a Status (config.STATUSES; new rows start as "TO DO") and an empty Comments cell. On a re-run,
--keep is a JSON file of the published tabs' values, {"<tab title>": [[header...], [row...], ...]}: rows that are still
flagged keep the Status and Comments Ori and Ayelet already set.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import time
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional

from . import config

CHECK_LABELS = {
    config.TOP_SITES: "Sites relevance",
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
    config.GAP_HOMEPAGE: "Gap analysis: homepage, not an article",
    config.MARKET_SHARE_DOMINANT: "Market share: dominant competitor",
    config.MARKET_SHARE_CLIENT_SWING: "Market share: client swing",
    config.DATA_MISSING: "Data missing",
}
# The order checks appear in a tab: data problems first, then money, then content.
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
    config.GAP_HOMEPAGE,
    config.MARKET_SHARE_DOMINANT,
    config.MARKET_SHARE_CLIENT_SWING,
    config.REPEAT_ARTICLES,
]
HEADER = ["Check", "Finding", "Article", "Threshold", "Details", "Found by", "Status", "Comments"]
WIDTHS = [190, 260, 320, 170, 420, 110, 130, 300]
STATUS_COLUMN = HEADER.index("Status")
SUMMARY_TITLE = "Summary"
SUMMARY_HEADER = ["Use case", "Use case ID", "Flags"] + config.STATUSES
SUMMARY_WIDTHS = [420, 220, 70] + [110] * len(config.STATUSES)
STATUS_COLOURS = {
    "TO DO": (0.96, 0.80, 0.80),
    "IN PROGRESS": (1.0, 0.95, 0.75),
    "FIXED": (0.81, 0.89, 0.97),
    "APPROVED": (0.85, 0.92, 0.83),
}
HEADER_FILL = (0.91, 0.93, 0.97)
MAX_ROWS = 1000


def month_label(period: str) -> str:
    return date(int(period[:4]), int(period[5:7]), 1).strftime("%b %Y")


def priority_folder(priority: str) -> str:
    priority = (priority or "").strip()
    return f"P{priority}" if priority else "No priority"


def workbook_title(period: str, folder: str, bot: str = config.BOT_SANITY) -> str:
    return f"{month_label(period)} - {folder} {config.BOTS[bot]['workbook']}"


def tab_title(name: str, taken: set) -> str:
    """A legal, unique tab name: brackets become parentheses, other reserved characters go."""
    title = name.replace("[", "(").replace("]", ")")
    title = re.sub(r"[:*?/\\]", " ", title)
    title = re.sub(r"\s+", " ", title).strip()[:90] or "Use case"
    base, n = title, 2
    while title.lower() in taken or title.lower() == SUMMARY_TITLE.lower():
        title, n = f"{base} ({n})", n + 1
    taken.add(title.lower())
    return title


# ---------- keeping the analysts' review across re-runs ----------


def _row_keys(check: str, finding: str, article: str) -> List[tuple]:
    """Ways to recognise the same flag in the last run: exact, then by the subject before ':' or '(' (the publisher,
    site or query, whose numbers may have moved), then by article."""
    subject = finding.split(":")[0].split("(")[0].strip()
    keys = [(check, finding), (check, "subject", subject)]
    if article:
        keys.append((check, "article", article))
    return keys


def kept_review(previous_rows: List[List[str]]) -> Dict[tuple, tuple]:
    """(Status, Comments) by row key, from a published tab's values (header row first)."""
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


# ---------- rows ----------


def tab_rows(flags: List[Dict[str, str]], kept: Dict[tuple, tuple]) -> List[List[str]]:
    order = {check: index for index, check in enumerate(CHECK_ORDER)}
    rows = [HEADER]
    flags = sorted(flags, key=lambda row: (order.get(row["check"], 99), row["value"]))
    if not flags:
        rows.append(["No flags", "Every check passed", "", "", "", "", "", ""])
    for row in flags:
        check = CHECK_LABELS.get(row["check"], row["check"])
        article = row.get("article", "")
        status, comments = config.STATUSES[0], ""
        for key in _row_keys(check, row["value"], article):
            if key in kept:
                status, comments = kept[key]
                break
        rows.append(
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
    return rows


def _quoted(title: str) -> str:
    return "'" + title.replace("'", "''") + "'"


def summary_rows(tabs: List[Dict]) -> List[List[str]]:
    """Live counts: the formulas read each tab's Status column, so they follow the analysts' edits."""
    rows = [SUMMARY_HEADER]
    for tab in tabs:
        status_range = f"{_quoted(tab['tab_title'])}!G2:G{MAX_ROWS}"
        name = tab["tab_title"].replace('"', '""')
        rows.append(
            [
                f'=HYPERLINK("#gid={tab["sheet_id"]}", "{name}")',
                tab["use_case_id"],
                f"=COUNTA({status_range})",
            ]
            + [f'=COUNTIF({status_range}, "{status}")' for status in config.STATUSES]
        )
    return rows


# ---------- the Sheets batch ----------


def _rgb(colour) -> Dict:
    red, green, blue = colour
    return {"rgbColor": {"red": red, "green": green, "blue": blue}}


def _cell(value: str) -> Dict:
    key = "formulaValue" if value.startswith("=") else "stringValue"
    return {"userEnteredValue": {key: value}}


def _sheet_requests(sheet_id: int, title: str, index: int, rows: List[List[str]], widths: List[int], statuses: bool) -> List[Dict]:
    columns = len(widths)
    requests: List[Dict] = [
        {
            "addSheet": {
                "properties": {
                    "sheetId": sheet_id,
                    "title": title,
                    "index": index,
                    "gridProperties": {"rowCount": MAX_ROWS, "columnCount": columns, "frozenRowCount": 1},
                }
            }
        },
        {
            "updateCells": {
                "start": {"sheetId": sheet_id, "rowIndex": 0, "columnIndex": 0},
                "rows": [{"values": [_cell(value) for value in row]} for row in rows],
                "fields": "userEnteredValue",
            }
        },
        {
            "repeatCell": {
                "range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": MAX_ROWS, "startColumnIndex": 0, "endColumnIndex": columns},
                "cell": {"userEnteredFormat": {"wrapStrategy": "WRAP", "verticalAlignment": "TOP"}},
                "fields": "userEnteredFormat.wrapStrategy,userEnteredFormat.verticalAlignment",
            }
        },
        {
            "repeatCell": {
                "range": {"sheetId": sheet_id, "startRowIndex": 0, "endRowIndex": 1, "startColumnIndex": 0, "endColumnIndex": columns},
                "cell": {"userEnteredFormat": {"textFormat": {"bold": True}, "backgroundColorStyle": _rgb(HEADER_FILL)}},
                "fields": "userEnteredFormat.textFormat.bold,userEnteredFormat.backgroundColorStyle",
            }
        },
        {"setBasicFilter": {"filter": {"range": {"sheetId": sheet_id, "startRowIndex": 0, "startColumnIndex": 0, "endColumnIndex": columns}}}},
    ]
    for column, width in enumerate(widths):
        requests.append(
            {
                "updateDimensionProperties": {
                    "range": {"sheetId": sheet_id, "dimension": "COLUMNS", "startIndex": column, "endIndex": column + 1},
                    "properties": {"pixelSize": width},
                    "fields": "pixelSize",
                }
            }
        )
    if statuses:
        status_range = {"sheetId": sheet_id, "startRowIndex": 1, "endRowIndex": MAX_ROWS, "startColumnIndex": STATUS_COLUMN, "endColumnIndex": STATUS_COLUMN + 1}
        requests.append(
            {
                "setDataValidation": {
                    "range": status_range,
                    "rule": {
                        "condition": {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": s} for s in config.STATUSES]},
                        "strict": True,
                        "showCustomUi": True,
                    },
                }
            }
        )
        for index_, status in enumerate(config.STATUSES):
            requests.append(
                {
                    "addConditionalFormatRule": {
                        "index": index_,
                        "rule": {
                            "ranges": [status_range],
                            "booleanRule": {
                                "condition": {"type": "TEXT_EQ", "values": [{"userEnteredValue": status}]},
                                "format": {"backgroundColorStyle": _rgb(STATUS_COLOURS[status])},
                            },
                        },
                    }
                }
            )
    return requests


def workbook_requests(tabs: List[Dict], tab_values: Dict[str, List[List[str]]], existing_sheet_ids: List[int], summary_id: int) -> List[Dict]:
    """One batch: add every use case tab, then the Summary in front (its formulas need the tabs to exist), then delete
    the tabs that were there before. The old tabs are renamed first: Sheets refuses a second tab with the same title."""
    requests: List[Dict] = [
        {"updateSheetProperties": {"properties": {"sheetId": sheet_id, "title": f"old-{sheet_id}"}, "fields": "title"}}
        for sheet_id in existing_sheet_ids
    ]
    for position, tab in enumerate(tabs):
        requests += _sheet_requests(tab["sheet_id"], tab["tab_title"], position, tab_values[tab["tab_title"]], WIDTHS, statuses=True)
    requests += _sheet_requests(summary_id, SUMMARY_TITLE, 0, summary_rows(tabs), SUMMARY_WIDTHS, statuses=False)
    requests += [{"deleteSheet": {"sheetId": sheet_id}} for sheet_id in existing_sheet_ids]
    return requests


def build_workbooks(
    flags: List[Dict[str, str]],
    use_cases: List[Dict[str, str]],
    period: str,
    out_dir: Path,
    previous: Optional[Dict[str, List[List[str]]]] = None,
    existing_sheet_ids: Optional[List[int]] = None,
    id_base: Optional[int] = None,
    bot: str = config.BOT_SANITY,
) -> List[Dict]:
    """Writes <folder>.batch.json per priority and workbooks.json; returns the workbook descriptions."""
    out_dir.mkdir(parents=True, exist_ok=True)
    existing = list(existing_sheet_ids or [])
    # Fresh sheet ids each run, so new tabs never clash with the ones the batch deletes.
    base = id_base if id_base is not None else 100_000 + (int(time.time()) % 20_000) * 1000
    by_case: Dict[str, List[Dict[str, str]]] = {}
    for row in flags:
        by_case.setdefault(row["use_case_id"], []).append(row)
    previous = previous or {}

    groups: Dict[str, List[Dict[str, str]]] = {}
    for meta in use_cases:
        groups.setdefault(priority_folder(meta.get("priority", "")), []).append(meta)

    workbooks = []
    for folder, metas in groups.items():
        taken: set = set()
        tabs, values = [], {}
        for meta in metas:
            use_case_id = meta["use_case_id"].strip()
            name = meta.get("dashboard") or use_case_id
            title = tab_title(name, taken)
            kept = kept_review(previous.get(title) or previous.get(use_case_id) or [])
            values[title] = tab_rows(by_case.get(use_case_id, []), kept)
            base += 1
            tabs.append(
                {
                    "use_case_id": use_case_id,
                    "use_case_name": name,
                    "tab_title": title,
                    "sheet_id": base,
                    "flags": len(by_case.get(use_case_id, [])),
                }
            )
        base += 1
        summary_id = base
        batch_path = out_dir / f"{folder}.batch.json"
        batch_path.write_text(json.dumps(workbook_requests(tabs, values, existing, summary_id), ensure_ascii=False))
        workbooks.append(
            {
                "priority_folder": folder,
                "bot": bot,
                "workbook_title": workbook_title(period, folder, bot),
                "batch_file": str(batch_path),
                "summary_sheet_id": summary_id,
                "tabs": tabs,
            }
        )
    (out_dir / "workbooks.json").write_text(json.dumps(workbooks, indent=2, ensure_ascii=False))
    return workbooks


def main() -> int:
    parser = argparse.ArgumentParser(description="One workbook per priority (Summary + a tab per use case) from a run's flags.")
    parser.add_argument("--bot", required=True, choices=sorted(config.BOTS), help="Whose workbook to build.")
    parser.add_argument("--flags", required=True, type=Path, help="The run's final flags CSV (automated + agent rows).")
    parser.add_argument(
        "--use-cases", type=Path, default=None, help="Default: use_cases.csv beside the flags file, or in its parent folder."
    )
    parser.add_argument("--period", required=True, help="Report period label, e.g. 2026-11-01.")
    parser.add_argument("--out-dir", type=Path, default=None, help="Default: a sheets/ folder beside the flags file.")
    parser.add_argument(
        "--existing-sheet-ids",
        default="",
        help="Comma-separated sheetIds already in the workbook (all of them); the batch deletes them after adding the new tabs.",
    )
    parser.add_argument("--keep", type=Path, default=None, help='JSON {"<tab title>": [[header], [row], ...]} of the published tabs.')
    args = parser.parse_args()
    use_cases_path = args.use_cases or next(
        (path for path in (args.flags.parent / "use_cases.csv", args.flags.parent.parent / "use_cases.csv") if path.exists()),
        args.flags.parent / "use_cases.csv",
    )
    with args.flags.open(newline="") as handle:
        flags = list(csv.DictReader(handle))
    allowed = set(config.BOTS[args.bot]["checks"])
    stray = sorted({row["check"] for row in flags} - allowed)
    if stray:
        parser.error(f"{args.flags} has checks the {args.bot} bot doesn't own: {', '.join(stray)}")
    with use_cases_path.open(newline="") as handle:
        use_cases = [row for row in csv.DictReader(handle) if (row.get("use_case_id") or "").strip()]
    existing = [int(value) for value in args.existing_sheet_ids.split(",") if value.strip()]
    previous = json.loads(args.keep.read_text()) if args.keep else None
    out_dir = args.out_dir or args.flags.parent / "sheets"
    workbooks = build_workbooks(flags, use_cases, args.period, out_dir, previous, existing, bot=args.bot)
    for book in workbooks:
        print(f"{book['priority_folder']} | {book['workbook_title']} | {book['batch_file']}")
        for tab in book["tabs"]:
            print(f"    {tab['tab_title']}: {tab['flags']} flags")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
