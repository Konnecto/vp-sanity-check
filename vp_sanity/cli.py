"""Run one bot's automated checks for a list of use cases and write the flags CSV. Reads staging only.

    python -m vp_sanity.cli --bot ai --use-cases runs/2026-11-01-p0/use_cases.csv --priority 0
    python -m vp_sanity.cli --bot sanity --use-cases runs/2026-11-01-p0/use_cases.csv --priority 0

Two bots (config.BOTS):
    ai      the AI commissions bot: AI commission change, publisher concentration, minimum sessions, zero-click vs
            last-click, run once per billed brand
    sanity  every other check, plus relevance_input.json for the agent's review of sites and queries

The use-case list comes from the refresh sheet (the agent writes it). Output, in <use cases folder>/<bot>/:
    flags.csv             one row per flag from the automated checks
    relevance_input.json  sanity bot only: every site and the top queries per use case, for the agent's review
    summary.json          what was checked and what was missing
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import config
from .ai import compute_ai, norm, resolve_cards
from .checks import AI_CLIENT_CHECKS, REPORT_CHECKS, SANITY_CLIENT_CHECKS, CaseData, Flag, relevance_input, run_checks

CSV_COLUMNS = [
    "priority",
    "use_case_id",
    "use_case_name",
    "client_name",
    "check",
    "value",
    "article",
    "threshold",
    "details",
    "staging_report_id",
    "previous_report_id",
    "source",
]


def previous_period(period_label: str) -> str:
    year, month = int(period_label[:4]), int(period_label[5:7])
    year, month = (year - 1, 12) if month == 1 else (year, month - 1)
    return f"{year:04d}-{month:02d}-01"


def default_period(today: Optional[date] = None) -> str:
    """The refresh reviewed in month M is the data of month M-1."""
    today = today or date.today()
    return previous_period(f"{today.year:04d}-{today.month:02d}-01")


def read_use_cases(path: Path, priority: Optional[str]) -> List[Dict[str, str]]:
    with path.open(newline="") as handle:
        rows = [row for row in csv.DictReader(handle) if (row.get("use_case_id") or "").strip()]
    if priority is not None:
        rows = [row for row in rows if (row.get("priority") or "").strip() == str(priority)]
    return rows


def client_for(dashboard: str, use_case: Optional[Dict], report_client: str) -> Tuple[str, List[str]]:
    """The client a dashboard bills: every use case competitor named in the dashboard name, plus the report's client.

    "Rue La La & Gilt" with a Gilt report bills Rue La La and Gilt together. Returns the display name and every
    name the client goes by in the report (brand names plus their domain labels, as the per-query results use).
    """
    competitors = [c for c in (use_case or {}).get("competitors") or [] if c.get("name")]
    lowered = (dashboard or "").lower()
    named = []
    for competitor in competitors:
        match = re.search(r"(?<![a-z0-9])" + re.escape(competitor["name"].lower()) + r"(?![a-z0-9])", lowered)
        if match:
            named.append((match.start(), competitor["name"]))
    brands = [name for _, name in sorted(named)]
    if report_client and norm(report_client) not in {norm(name) for name in brands}:
        brands.append(report_client)
    names = list(brands)
    for competitor in competitors:
        if norm(competitor["name"]) in {norm(brand) for brand in brands}:
            names.extend(domain.get("domain_label") or "" for domain in competitor.get("domains") or [])
    return " & ".join(brands), [name for name in names if name]


def billed_clients(use_case: Optional[Dict], report_client: str, use_case_id: str = "") -> List[Tuple[str, List[str]]]:
    """The clients whose AI is checked, each as (name, every name it goes by in the report).

    Backstage builds one payload per client (buildPartnerizeBody takes a single client name), so a use case whose
    brands are separate Partnerize campaigns (multi_client_brands, e.g. Gilt and Rue La La) bills each brand on its
    own: their AI commissions are never added. config.BILLED_CLIENTS limits a use case to some brands. Otherwise the
    report's client is the one billed.
    """
    use_case = use_case or {}
    competitors = [c for c in use_case.get("competitors") or [] if c.get("name")]
    brands: List[str] = list(config.BILLED_CLIENTS.get(use_case_id.strip(), []))
    if not brands and use_case.get("multi_client_brands"):
        for entry in use_case.get("multi_client_normalization") or []:
            name = (entry.get("competitor_name") or "").strip()
            if name and norm(name) not in {norm(brand) for brand in brands}:
                brands.append(name)
    if not brands and report_client:
        brands = [report_client]
    clients = []
    for brand in brands:
        names = [brand]
        for competitor in competitors:
            if norm(competitor["name"]) == norm(brand):
                names.extend(domain.get("domain_label") or "" for domain in competitor.get("domains") or [])
        clients.append((brand, [name for name in names if name]))
    return clients


def pick_previous(reports: List[Dict], client_name: str) -> Optional[Dict]:
    key = norm(client_name)
    return next((report for report in reports if norm(report.get("client_name")) == key), reports[0] if reports else None)


def flag_row(meta: Dict[str, str], client: str, flag: Flag, staging_id: str = "", previous_id: str = "") -> Dict[str, str]:
    return {
        "priority": meta.get("priority", ""),
        "use_case_id": meta["use_case_id"],
        "use_case_name": meta.get("dashboard") or meta.get("use_case_name", ""),
        "client_name": client,
        "check": flag.check,
        "value": flag.value,
        "article": flag.article,
        "threshold": flag.threshold,
        "details": flag.details,
        "staging_report_id": staging_id,
        "previous_report_id": previous_id,
        "source": "script",
    }


def check_use_case(staging, meta: Dict[str, str], period: str, prev_period: str, bot: str = config.BOT_SANITY):
    """Returns (csv rows, relevance entries, summary entry) for one use case, with the checks of one bot."""
    from .db import fetch_publisher_metrics, fetch_reports, fetch_use_case

    use_case_id = meta["use_case_id"].strip()
    rows: List[Dict[str, str]] = []
    relevance: List[Dict] = []
    summary = {"use_case_id": use_case_id, "name": meta.get("dashboard", ""), "reports": 0, "flags": 0, "notes": []}

    current_reports = fetch_reports(staging, use_case_id, period)
    if not current_reports:
        rows.append(
            flag_row(meta, "", Flag(config.DATA_MISSING, f"no staging report for {period}", "report present", "Nothing to check."))
        )
        summary["notes"].append("no staging report")
        return rows, relevance, summary

    previous_reports = fetch_reports(staging, use_case_id, prev_period)
    if not previous_reports:
        summary["notes"].append(f"no staging report for {prev_period}: month-over-month checks skipped")
    use_case = fetch_use_case(staging, use_case_id)
    is_ai = bot == config.BOT_AI
    uses_v2 = is_ai and period >= config.V2_FROM_PERIOD
    metrics_now = fetch_publisher_metrics(staging, use_case_id, period) if uses_v2 else []
    metrics_before = fetch_publisher_metrics(staging, use_case_id, prev_period) if uses_v2 and previous_reports else []
    if is_ai and not uses_v2:
        summary["notes"].append("period before the v2 AI formula: AI checks skipped")

    for report in current_reports:
        report_client = report.get("client_name") or ""
        client, names = client_for(meta.get("dashboard", ""), use_case, report_client)
        if norm(client) != norm(report_client):
            summary["notes"].append(f"report client {report_client!r}; checked as {client!r} (brands named in the dashboard)")
        previous = pick_previous(previous_reports, report_client)
        staging_id, previous_id = str(report.get("_id", "")), str(previous.get("_id", "")) if previous else ""
        case = CaseData(client, report, None, previous, None, client_names=names)
        if not is_ai:
            for flag in run_checks(case, REPORT_CHECKS):
                rows.append(flag_row(meta, client, flag, staging_id, previous_id))
        billed = billed_clients(use_case, report_client, use_case_id)
        label_brand = len(billed) > 1 or any(norm(brand) != norm(client) for brand, _ in billed)
        if label_brand:
            summary["notes"].append("client checks run for: " + ", ".join(brand for brand, _ in billed))
        client_checks = AI_CLIENT_CHECKS if is_ai else SANITY_CLIENT_CHECKS
        for brand, brand_names in billed:
            ai_now = compute_ai(report, resolve_cards(metrics_now, brand_names), brand_names) if uses_v2 else None
            ai_before = (
                compute_ai(previous, resolve_cards(metrics_before, brand_names), brand_names) if uses_v2 and previous else None
            )
            brand_case = CaseData(brand, report, ai_now, previous, ai_before, client_names=brand_names)
            for flag in run_checks(brand_case, client_checks):
                if label_brand:
                    flag = Flag(flag.check, f"{brand}: {flag.value}", flag.threshold, flag.details, flag.article)
                rows.append(flag_row(meta, brand, flag, staging_id, previous_id))
        if not is_ai:
            entry = relevance_input(case, use_case)
            entry.update(
                {
                    "use_case_id": use_case_id,
                    "use_case_name": meta.get("dashboard", ""),
                    "priority": meta.get("priority", ""),
                    "staging_report_id": staging_id,
                    "previous_report_id": previous_id,
                }
            )
            relevance.append(entry)
        summary["reports"] += 1
    summary["flags"] = len(rows)
    return rows, relevance, summary


def write_csv(path: Path, rows: List[Dict[str, str]]):
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="VP monthly sanity checks (read-only).")
    parser.add_argument(
        "--bot",
        required=True,
        choices=sorted(config.BOTS),
        help="ai: the AI commission checks. sanity: every other check, plus input for the relevance review.",
    )
    parser.add_argument("--use-cases", required=True, type=Path, help="CSV with use_case_id, dashboard, priority, ...")
    parser.add_argument("--priority", help="Only rows with this priority (e.g. 0). Default: every row in the file.")
    parser.add_argument("--period", default=None, help="Report period label, e.g. 2026-11-01. Default: last month.")
    parser.add_argument("--out-dir", type=Path, default=None, help="Default: <the use-cases file's folder>/<bot>.")
    parser.add_argument("--env-file", type=Path, default=Path(__file__).resolve().parents[2] / ".env")
    parser.add_argument("--staging-env", default=config.ENV_STAGING, help="Name of the staging connection string.")
    args = parser.parse_args(argv)

    from .db import ReadOnlyDb, resolve_uri

    period = args.period or default_period()
    prev_period = previous_period(period)
    out_dir = args.out_dir or args.use_cases.parent / args.bot
    out_dir.mkdir(parents=True, exist_ok=True)
    use_cases = read_use_cases(args.use_cases, args.priority)
    if not use_cases:
        print("No use cases to check.", file=sys.stderr)
        return 1

    staging = ReadOnlyDb(resolve_uri(args.staging_env, args.env_file), "staging")
    all_rows: List[Dict[str, str]] = []
    all_relevance: List[Dict] = []
    summaries: List[Dict] = []
    try:
        for meta in use_cases:
            try:
                rows, relevance, summary = check_use_case(staging, meta, period, prev_period, args.bot)
            except Exception as error:  # one broken use case must not stop the run
                rows, relevance = [
                    flag_row(meta, "", Flag(config.DATA_MISSING, "check failed", "runs cleanly", f"{type(error).__name__}: {error}"))
                ], []
                summary = {"use_case_id": meta["use_case_id"], "name": meta.get("dashboard", ""), "error": str(error)}
            all_rows.extend(rows)
            all_relevance.extend(relevance)
            summaries.append(summary)
            print(f"{meta.get('dashboard') or meta['use_case_id']}: {len(rows)} flags", file=sys.stderr)
    finally:
        staging.close()

    write_csv(out_dir / "flags.csv", all_rows)
    if args.bot == config.BOT_SANITY:
        (out_dir / "relevance_input.json").write_text(json.dumps(all_relevance, indent=2, default=str))
    summary = {"bot": args.bot, "period": period, "previous_period": prev_period, "priority": args.priority, "use_cases": summaries}
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2))
    print(f"Wrote {len(all_rows)} flags for {len(use_cases)} use cases to {out_dir}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
