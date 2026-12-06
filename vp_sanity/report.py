"""Split a run's final flags into one report file per use case, ready to upload as a Google Sheet.

    python -m vp_sanity.report --flags runs/2026-11-01-p0/flags.csv --period 2026-11-01

Writes runs/.../sheets/<use_case_id>.csv plus sheets/index.json, which lists each file with the Google Sheet title
to give it and the priority folder (P0, P1, …) it belongs in.
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import date
from pathlib import Path
from typing import Dict, List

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
HEADER = ["Check", "Finding", "Threshold", "Details", "Found by", "Client", "Staging report", "Previous month report"]


def sheet_title(period: str, use_case_name: str) -> str:
    month = date(int(period[:4]), int(period[5:7]), 1).strftime("%b %Y")
    return f"{month} - {use_case_name}"


def priority_folder(priority: str) -> str:
    priority = (priority or "").strip()
    return f"P{priority}" if priority else "No priority"


def build_reports(flags: List[Dict[str, str]], use_cases: List[Dict[str, str]], period: str, out_dir: Path) -> List[Dict]:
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
        path = out_dir / f"{use_case_id}.csv"
        with path.open("w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(HEADER)
            if not rows:
                writer.writerow(["No flags", "Every check passed", "", "", "", "", "", ""])
            for row in rows:
                writer.writerow(
                    [
                        CHECK_LABELS.get(row["check"], row["check"]),
                        row["value"],
                        row["threshold"],
                        row["details"],
                        "Agent review" if row.get("source") == "agent" else "Automated",
                        row.get("client_name", ""),
                        row.get("staging_report_id", ""),
                        row.get("previous_report_id", ""),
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
    args = parser.parse_args()
    use_cases_path = args.use_cases or args.flags.parent / "use_cases.csv"
    with args.flags.open(newline="") as handle:
        flags = list(csv.DictReader(handle))
    with use_cases_path.open(newline="") as handle:
        use_cases = [row for row in csv.DictReader(handle) if (row.get("use_case_id") or "").strip()]
    index = build_reports(flags, use_cases, args.period, args.out_dir or args.flags.parent / "sheets")
    for entry in index:
        print(f"{entry['priority_folder']} | {entry['sheet_title']} | {entry['flags']} flags")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
