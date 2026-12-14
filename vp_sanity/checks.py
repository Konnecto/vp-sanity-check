"""The automated checks. Each takes one use case's data and returns the flags it raises.

The relevance of the top sites and queries is judged by the agent, not here: `relevance_input` only gathers
what it reads.
"""
from __future__ import annotations

import math
import re
import statistics
from dataclasses import dataclass, field
from typing import Dict, List, Optional
from urllib.parse import urlsplit

from . import config
from .ai import AiResult, client_keys, norm


@dataclass
class Flag:
    check: str
    value: str
    threshold: str
    details: str
    article: str = ""


@dataclass
class CaseData:
    """One client's report in a use case: this month's staging report against last month's staging report."""

    client_name: str  # for display; several brands billed together read "Rue La La & Gilt"
    current: Dict
    ai_current: Optional[AiResult]
    previous: Optional[Dict] = None
    ai_previous: Optional[AiResult] = None
    notes: List[str] = field(default_factory=list)
    # Every name the client goes by in the report: brand names and their domain labels. Empty: client_name alone.
    client_names: List[str] = field(default_factory=list)

    @property
    def keys(self) -> set:
        return client_keys(self.client_names or [self.client_name])


def pct(value: float, digits: int = 1) -> str:
    return f"{value * 100:.{digits}f}%"


def signed_pct(value: float) -> str:
    return f"{value * 100:+.0f}%"


# ---------- per-query data ----------


def query_stats(report: Dict, clients) -> Optional[List[Dict]]:
    """Per query: total and client attributed sessions. None when the report has no per-query results."""
    per_query = report.get("url_competitor_clickless_affiliations_per_query")
    if per_query is None:
        return None
    keys = client_keys(clients)
    stats: Dict[str, Dict] = {}
    for entry in per_query:
        query = (entry.get("query") or "").strip()
        if not query:
            continue
        row = stats.setdefault(query, {"query": query, "sessions": 0.0, "client_sessions": 0.0})
        for result in entry.get("results") or []:
            sessions = float(result.get("attributed_sessions") or 0)
            row["sessions"] += sessions
            if norm(result.get("competitor")) in keys:
                row["client_sessions"] += sessions
    return sorted(stats.values(), key=lambda row: row["sessions"], reverse=True)


# ---------- checks ----------


def check_non_publisher_share(case: CaseData) -> List[Flag]:
    def publisher_share(report: Dict) -> Optional[float]:
        table = report.get("soft_affiliation_table") or []
        total = sum(float(item.get("soft_affiliation_share") or 0) for item in table)
        if total <= 0:
            return None
        return sum(float(item.get("soft_affiliation_share") or 0) for item in table if item.get("is_affiliate") is True) / total

    if not case.previous:
        return []
    now, before = publisher_share(case.current), publisher_share(case.previous)
    if now is None or before is None or abs(now - before) < config.NON_PUBLISHER_SHARE_PP:
        return []
    return [
        Flag(
            config.NON_PUBLISHER_SHARE,
            f"publishers {pct(before, 0)} -> {pct(now, 0)} of credit",
            f"±{config.NON_PUBLISHER_SHARE_PP * 100:.0f} pp",
            f"Non-publishers now hold {pct(1 - now, 0)} of credit (was {pct(1 - before, 0)}). "
            "They are never billed, so their share comes out of billed AI.",
        )
    ]


def _log_ratio(now: float, before: float) -> Optional[float]:
    return math.log(now / before) if now > 0 and before > 0 else None


def explain_ai_change(now: AiResult, before: AiResult) -> str:
    """Which factor moved the total, then the publishers behind it."""
    parts = []
    terms = {
        "TOTAL": (now.total, before.total),
        "INDEX": (now.index, before.index),
        "SHARES": (now.share_term, before.share_term),
    }
    logs = {name: _log_ratio(*values) for name, values in terms.items()}
    # Weights only add up when every factor has a log; a factor at 0 in either month leaves them meaningless.
    total_log = sum(logs.values()) if all(value is not None for value in logs.values()) else 0
    for name, (value_now, value_before) in terms.items():
        if logs[name] is None:
            parts.append(f"{name} {value_before:.4g} -> {value_now:.4g}")
            continue
        change = value_now / value_before - 1
        weight = f", {logs[name] / total_log * 100:.0f}% of the change" if total_log else ""
        parts.append(f"{name} {signed_pct(change)}{weight}")

    before_rows = {norm(row.affiliate): row for row in before.publisher_rows}
    now_rows = {norm(row.affiliate): row for row in now.publisher_rows}
    movers = []
    for key in set(before_rows) | set(now_rows):
        old, new = before_rows.get(key), now_rows.get(key)
        delta = (new.ai if new else 0) - (old.ai if old else 0)
        if delta:
            movers.append((abs(delta), key, old, new))
    movers.sort(reverse=True)
    lines = []
    for _, key, old, new in movers[:5]:
        name = (new or old).affiliate
        if not old:
            lines.append(f"{name} new: {new.ai}")
        elif not new:
            lines.append(f"{name} gone (was {old.ai})")
        else:
            moved = []
            if abs(new.publisher_share - old.publisher_share) > 1e-12:
                moved.append(f"publisher share {old.publisher_share:.4f}->{new.publisher_share:.4f}")
            if abs(new.client_share - old.client_share) > 1e-12:
                moved.append(f"client share {old.client_share:.4f}->{new.client_share:.4f}")
            lines.append(f"{name} {old.ai}->{new.ai} ({', '.join(moved) or 'total/index only'})")
    return "; ".join(parts) + (". Top publishers: " + "; ".join(lines) if lines else "")


def check_ai_change(case: CaseData) -> List[Flag]:
    if not case.ai_current or not case.ai_previous:
        return []
    now, before = case.ai_current.sum_ai, case.ai_previous.sum_ai
    delta = now - before
    if abs(delta) < config.AI_CHANGE_ABS:
        return []
    if before > 0 and abs(delta) / before < config.AI_CHANGE_PCT:
        return []
    change = f" ({signed_pct(delta / before)})" if before > 0 else ""
    return [
        Flag(
            config.AI_CHANGE,
            f"{before:,} -> {now:,}{change}",
            f"±{config.AI_CHANGE_PCT * 100:.0f}% and ±{config.AI_CHANGE_ABS:,}",
            explain_ai_change(case.ai_current, case.ai_previous),
        )
    ]


def check_concentration_publisher(case: CaseData) -> List[Flag]:
    ai = case.ai_current
    if not ai or ai.sum_ai <= 0:
        return []
    top = max(ai.publisher_rows, key=lambda row: row.ai)
    share = top.ai / ai.sum_ai
    if share <= config.CONCENTRATION_PUBLISHER_SHARE:
        return []
    return [
        Flag(
            config.CONCENTRATION_PUBLISHER,
            f"{top.affiliate} {pct(share, 0)} of AI",
            f"> {pct(config.CONCENTRATION_PUBLISHER_SHARE, 0)}",
            f"{top.affiliate} earns {top.ai:,} of {ai.sum_ai:,} AI commissions.",
        )
    ]


def check_concentration_query(case: CaseData) -> List[Flag]:
    stats = query_stats(case.current, case.keys)
    client_total = sum(row["client_sessions"] for row in stats or [])
    if not stats or client_total <= 0:
        return []
    top_query = max(stats, key=lambda row: row["client_sessions"])
    share = top_query["client_sessions"] / client_total
    if share <= config.CONCENTRATION_QUERY_SHARE:
        return []
    return [
        Flag(
            config.CONCENTRATION_QUERY,
            f"\"{top_query['query']}\" {pct(share, 0)}",
            f"> {pct(config.CONCENTRATION_QUERY_SHARE, 0)}",
            f"Share of {case.client_name}'s attributed sessions from one query "
            f"({top_query['client_sessions']:.2f} of {client_total:.2f}), used as a proxy for its share of AI.",
        )
    ]


def check_concentration(case: CaseData) -> List[Flag]:
    return check_concentration_publisher(case) + check_concentration_query(case)


def check_minimum_queries(case: CaseData) -> List[Flag]:
    stats = query_stats(case.current, case.keys)
    if stats is None:
        count, source = len(case.current.get("top_searches") or []), "top_searches"
    else:
        count, source = len(stats), "per-query results"
    if count >= config.MIN_QUERIES_COUNT:
        return []
    return [
        Flag(
            config.MIN_QUERIES,
            f"{count} queries",
            f"< {config.MIN_QUERIES_COUNT}",
            f"Distinct queries left in the report ({source}).",
        )
    ]


def check_minimum_sessions(case: CaseData) -> List[Flag]:
    stats = query_stats(case.current, case.keys)
    if stats is None or not case.ai_current or case.ai_current.sum_ai <= 0:
        return []
    client_total = sum(row["client_sessions"] for row in stats)
    if client_total > config.MIN_SESSIONS_COUNT:
        return []
    queries = [f"\"{row['query']}\" {row['client_sessions']:.2f}" for row in stats if row["client_sessions"] > 0]
    return [
        Flag(
            config.MIN_SESSIONS,
            f"{client_total:.2f} sessions behind {case.ai_current.sum_ai:,} AI",
            f"<= {config.MIN_SESSIONS_COUNT}",
            "Client attributed sessions by query: " + ("; ".join(queries[:10]) or "none"),
        )
    ]


def check_zero_vs_last_click(case: CaseData) -> List[Flag]:
    """Flag billed publishers with AI and 0 last-click, and those whose AI / last-click ratio is an outlier.

    A ratio above 1 is normal (a site cited in AI Overviews more than it sells), so the test is against the use
    case's median ratio, not against a fixed limit.
    """
    ai = case.ai_current
    if not ai:
        return []
    billed = [row for row in ai.publisher_rows if row.in_payload]
    flags = []
    for row in billed:
        if row.last_click <= 0:
            flags.append(
                Flag(
                    config.ZERO_VS_LAST_CLICK,
                    f"{row.affiliate}: {row.ai:,} AI, 0 last-click",
                    "AI with 0 last-click",
                    "AI commissions with no last-click conversions.",
                )
            )
    ratios = {row.affiliate: row.ai / row.last_click for row in billed if row.last_click > 0}
    if len(ratios) < config.ZERO_VS_LAST_CLICK_MIN_PUBLISHERS:
        return flags
    median = statistics.median(ratios.values())
    limit = median * config.ZERO_VS_LAST_CLICK_MEDIAN_MULTIPLE
    for row in billed:
        ratio = ratios.get(row.affiliate)
        if ratio is None or ratio <= limit:
            continue
        flags.append(
            Flag(
                config.ZERO_VS_LAST_CLICK,
                f"{row.affiliate}: {row.ai:,} AI / {row.last_click:,.0f} last-click = {ratio:.1f}x",
                f"> {config.ZERO_VS_LAST_CLICK_MEDIAN_MULTIPLE:g} x median ratio ({median:.1f}x)",
                f"AI is {ratio:.1f}x last-click conversions, {ratio / median:.1f}x the use case median of {median:.1f}x.",
            )
        )
    return flags


def check_top_up(case: CaseData) -> List[Flag]:
    report = case.current
    table_rows = [item.get("affiliate") for item in report.get("soft_affiliation_table") or [] if item.get("top_up") is True]
    query_rows = 0
    for entry in report.get("url_competitor_clickless_affiliations_per_query") or []:
        if entry.get("top_up") is True:
            query_rows += 1
        query_rows += sum(1 for result in entry.get("results") or [] if result.get("top_up") is True)
    if not table_rows and not query_rows:
        return []
    return [
        Flag(
            config.TOP_UP,
            f"{len(table_rows)} publisher rows, {query_rows} query rows",
            "any top_up: true",
            "Topped-up publishers: " + (", ".join(str(name) for name in table_rows[:15]) or "none in the table"),
        )
    ]


def _article_key(url: Optional[str]) -> str:
    if not url:
        return ""
    parts = urlsplit(url.strip().lower())
    host = parts.netloc[4:] if parts.netloc.startswith("www.") else parts.netloc
    return host + parts.path.rstrip("/")


def check_repeat_articles(case: CaseData) -> List[Flag]:
    if not case.previous:
        return []
    current = [_article_key(item.get("article")) for item in case.current.get("citation_gap_analysis") or []]
    current = [key for key in current if key][: config.REPEAT_ARTICLES_TOP_N]
    previous = {_article_key(item.get("article")) for item in case.previous.get("citation_gap_analysis") or []}
    if not current:
        return []
    repeated = [key for key in current if key in previous]
    share = len(repeated) / len(current)
    if share <= config.REPEAT_ARTICLES_SHARE:
        return []
    return [
        Flag(
            config.REPEAT_ARTICLES,
            f"{len(repeated)} of top {len(current)} ({pct(share, 0)})",
            f"> {pct(config.REPEAT_ARTICLES_SHARE, 0)}",
            "Also in last month's gap analysis: " + ", ".join(repeated[:5]),
        )
    ]


_LOCALE = re.compile(r"^[a-z]{2}([-_][a-z]{2})?$")


def is_homepage(url: Optional[str]) -> bool:
    """True for a site's home page: no path, or only locale / index segments ("/", "/en-us/", "/index.html").

    The query string and fragment are ignored ("https://www.cbsnews.com/?googsrc=ai-uk" is the homepage).
    """
    if not url or not url.strip():
        return False
    parts = urlsplit(url.strip() if "//" in url else "//" + url.strip())
    segments = [segment for segment in parts.path.lower().split("/") if segment]
    return all(_LOCALE.match(segment) or segment in config.GAP_HOMEPAGE_SEGMENTS for segment in segments)


def check_gap_homepage(case: CaseData) -> List[Flag]:
    """One flag per gap analysis row whose article is a homepage: the publisher may be relevant, but the gap
    analysis must show a specific article, so the row should be removed from it."""
    flags = []
    for rank, item in enumerate(case.current.get("citation_gap_analysis") or [], start=1):
        url = item.get("article")
        if not is_homepage(url):
            continue
        publisher = item.get("publisher") or urlsplit(url if "//" in url else "//" + url).netloc
        flags.append(
            Flag(
                config.GAP_HOMEPAGE,
                f"{publisher} homepage (row {rank})",
                "homepage, not an article",
                "The publisher may be relevant, but this row is its homepage, not a specific article: remove it from "
                "the gap analysis.",
                article=url.strip(),
            )
        )
    return flags


def market_shares(report: Dict) -> Dict[str, float]:
    """The report month's zero-click market share as fractions, by competitor."""
    by_period = report.get("competitor_affiliation_share_by_period") or []
    period = report.get("period_label")
    entry = next((item for item in by_period if item.get("periodLabel") == period), None)
    if entry is None and by_period:
        entry = max(by_period, key=lambda item: item.get("periodLabel") or "")
    if entry:
        shares = {item.get("name"): float(item.get("value") or 0) for item in entry.get("items") or []}
    else:
        shares = {
            item.get("competitor"): float(item.get("soft_affiliation_share") or 0)
            for item in report.get("competitor_affiliation_share") or []
        }
    if shares and max(shares.values()) > 1:  # stored as percentages
        shares = {name: value / 100 for name, value in shares.items()}
    return shares


def check_market_share_dominant(case: CaseData) -> List[Flag]:
    now = market_shares(case.current)
    if not now:
        return []
    leader, share = max(now.items(), key=lambda item: item[1])
    if share <= config.MARKET_SHARE_DOMINANT_SHARE:
        return []
    return [
        Flag(
            config.MARKET_SHARE_DOMINANT,
            f"{leader} {pct(share)}",
            f"> {pct(config.MARKET_SHARE_DOMINANT_SHARE, 0)}",
            "One competitor holds most of the zero-click market share.",
        )
    ]


def check_market_share_client(case: CaseData) -> List[Flag]:
    flags: List[Flag] = []
    now = market_shares(case.current)
    if case.previous and now:
        before = market_shares(case.previous)
        keys = case.keys
        mine_now = [value for name, value in now.items() if norm(name) in keys]
        mine_before = [value for name, value in before.items() if norm(name) in keys]
        client_now = sum(mine_now) if mine_now else None
        client_before = sum(mine_before) if mine_before else None
        if client_now is not None and client_before:
            change = client_now / client_before - 1
            if abs(change) > config.MARKET_SHARE_CLIENT_RELATIVE_CHANGE:
                flags.append(
                    Flag(
                        config.MARKET_SHARE_CLIENT_SWING,
                        f"{case.client_name} {pct(client_before)} -> {pct(client_now)} ({signed_pct(change)})",
                        f"±{pct(config.MARKET_SHARE_CLIENT_RELATIVE_CHANGE, 0)} relative",
                        "The client's own zero-click share moved by more than half against last month.",
                    )
                )
    return flags


def check_market_share(case: CaseData) -> List[Flag]:
    return check_market_share_dominant(case) + check_market_share_client(case)


# Two bots share these checks. The AI commissions bot (--bot ai) owns the checks computed from the client's AI
# commissions; the sanity bot (--bot sanity) owns everything else, plus the agent's relevance review.
#
# Sanity bot, about the report as a whole: the same for every brand the use case bills.
REPORT_CHECKS = [
    check_non_publisher_share,
    check_minimum_queries,
    check_top_up,
    check_repeat_articles,
    check_gap_homepage,
    check_market_share_dominant,
]
# Sanity bot, about one billed client: its sessions and market share.
SANITY_CLIENT_CHECKS = [
    check_concentration_query,
    check_market_share_client,
]
# AI commissions bot, about one billed client: its AI commissions (its own Partnerize payload).
AI_CLIENT_CHECKS = [
    check_ai_change,
    check_concentration_publisher,
    check_minimum_sessions,
    check_zero_vs_last_click,
]
AUTOMATED_CHECKS = REPORT_CHECKS + AI_CLIENT_CHECKS + SANITY_CLIENT_CHECKS


def run_checks(case: CaseData, checks=None) -> List[Flag]:
    flags: List[Flag] = []
    for check in checks or AUTOMATED_CHECKS:
        flags.extend(check(case))
    return flags


# ---------- input for the agent's relevance review ----------


def article_stats(report: Dict) -> Dict[str, Dict]:
    """Per article (keyed by _article_key): attributed sessions and the queries that led to it."""
    stats: Dict[str, Dict] = {}
    for entry in report.get("url_competitor_clickless_affiliations_per_query") or []:
        query = (entry.get("query") or "").strip()
        for result in entry.get("results") or []:
            url = _article_key(result.get("url"))
            if not url:
                continue
            sessions = float(result.get("attributed_sessions") or 0)
            row = stats.setdefault(url, {"sessions": 0.0, "queries": {}})
            row["sessions"] += sessions
            if query:
                row["queries"][query] = row["queries"].get(query, 0.0) + sessions
    return stats


def _top(counts: Dict[str, float], n: int) -> List[Dict]:
    ranked = sorted(counts.items(), key=lambda item: item[1], reverse=True)[:n]
    return [{"name": name, "sessions": round(value, 2)} for name, value in ranked]


def relevance_input(case: CaseData, use_case: Optional[Dict]) -> Dict:
    """What the agent reviews: every site in the report (ranked by share of credit) with its articles and the queries
    behind each, and the top queries with the articles they led to. Off-topic articles are flagged; a query is flagged
    only if it led to one."""
    use_case = use_case or {}
    table = sorted(
        case.current.get("soft_affiliation_table") or [],
        key=lambda item: float(item.get("soft_affiliation_share") or 0),
        reverse=True,
    )[: config.TOP_SITES_N]
    articles = article_stats(case.current)

    def site_articles(item: Dict) -> List[Dict]:
        urls = item.get("articles") or []
        keys = [_article_key(url) for url in urls]
        rows, seen = [], set()
        for url, key in zip(urls, keys):
            if key in seen:
                continue
            seen.add(key)
            found = articles.get(key, {"sessions": 0.0, "queries": {}})
            # Several articles behind one key (YouTube videos differ only in ?v=): the queries can't tell which one.
            shared = keys.count(key) > 1
            rows.append(
                {
                    "url": f"{key} (any of {keys.count(key)} pages)" if shared else url,
                    "sessions": round(found["sessions"], 2),
                    "queries": [row["name"] for row in _top(found["queries"], config.QUERIES_PER_ARTICLE_N)],
                }
            )
        rows.sort(key=lambda row: row["sessions"], reverse=True)
        return rows[: config.ARTICLES_PER_SITE_N]

    query_urls: Dict[str, Dict[str, float]] = {}
    for url, found in articles.items():
        for query, sessions in found["queries"].items():
            query_urls.setdefault(query, {})[url] = query_urls.setdefault(query, {}).get(url, 0.0) + sessions

    stats = query_stats(case.current, case.keys)
    if stats is None:
        queries = [{"query": query} for query in (case.current.get("top_searches") or [])[: config.TOP_QUERIES_N]]
    else:
        queries = [
            {
                "query": row["query"],
                "sessions": round(row["sessions"], 2),
                "client_sessions": round(row["client_sessions"], 2),
                "articles": [item["name"] for item in _top(query_urls.get(row["query"], {}), config.ARTICLES_PER_QUERY_N)],
            }
            for row in stats[: config.TOP_QUERIES_N]
        ]
    return {
        "client_name": case.client_name,
        "use_case_context": (use_case.get("vantage_point") or {}).get("use_case_context"),
        "industry": use_case.get("industry"),
        "country": use_case.get("country"),
        "product_keywords": use_case.get("product_keywords") or [],
        "competitors": [competitor.get("name") for competitor in use_case.get("competitors") or []],
        "sites": [
            {
                "rank": rank,
                "site": item.get("affiliate"),
                "is_publisher": item.get("is_affiliate") is True,
                "share": round(float(item.get("soft_affiliation_share") or 0), 4),
                "article_count": len(item.get("articles") or []),
                "articles": site_articles(item),
            }
            for rank, item in enumerate(table, 1)
        ],
        "top_queries": queries,
    }
