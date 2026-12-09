"""Read-only access to the staging Titan database.

Only find and aggregate are exposed, so nothing in this project can write to Mongo by mistake. The agent never
connects to prod: a connection string pointing at a production database is refused.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional

REPORTS = "clickless_affiliation_index_reports"
METRICS = "affiliate_use_case_metrics"
USE_CASES = "use_cases"

# A report is megabytes; read only what the checks use.
REPORT_PROJECTION = {
    "use_case_id": 1,
    "use_case_name": 1,
    "period_label": 1,
    "client_name": 1,
    "created_at": 1,
    "vantage_point_version": 1,
    "soft_affiliation_index": 1,
    "competitor_affiliation_share": 1,
    "competitor_affiliation_share_by_period": 1,
    "competitor_affiliation_per_affiliate": 1,
    "soft_affiliation_table.affiliate": 1,
    "soft_affiliation_table.soft_affiliation_share": 1,
    "soft_affiliation_table.is_affiliate": 1,
    "soft_affiliation_table.top_up": 1,
    "soft_affiliation_table.articles": 1,
    "url_competitor_clickless_affiliations_per_query.query": 1,
    "url_competitor_clickless_affiliations_per_query.top_up": 1,
    "url_competitor_clickless_affiliations_per_query.results.competitor": 1,
    "url_competitor_clickless_affiliations_per_query.results.attributed_sessions": 1,
    "url_competitor_clickless_affiliations_per_query.results.top_up": 1,
    "url_competitor_clickless_affiliations_per_query.results.url": 1,
    "top_searches": 1,
    "citation_gap_analysis.article": 1,
    "citation_gap_analysis.publisher": 1,
}

USE_CASE_PROJECTION = {
    "use_case_name": 1,
    "priority": 1,
    "product_keywords": 1,
    "competitors.name": 1,
    "competitors.domains": 1,
    "country": 1,
    "industry": 1,
    "vantage_point.use_case_context": 1,
    "vantage_point.version": 1,
    "multi_client_brands": 1,
    "multi_client_normalization.competitor_name": 1,
}


def load_env_file(path: Path) -> Dict[str, str]:
    """Parse KEY=VALUE lines; values may be quoted. Nothing is exported to the process environment."""
    values: Dict[str, str] = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def resolve_uri(name: str, env_file: Optional[Path]) -> str:
    uri = os.environ.get(name)
    if not uri and env_file and env_file.exists():
        uri = load_env_file(env_file).get(name)
    if not uri:
        raise SystemExit(f"Missing connection string {name} (looked in the environment and {env_file}).")
    return uri


def is_production_database(name: str) -> bool:
    return "prod" in (name or "").lower()


class ReadOnlyDb:
    """The staging Titan database, reads only."""

    def __init__(self, uri: str, label: str = "staging"):
        from pymongo import MongoClient  # imported here so tests run without pymongo
        from pymongo.uri_parser import parse_uri

        database = parse_uri(uri).get("database") or ""
        if is_production_database(database):
            raise SystemExit(f"Refusing to connect: the {label} connection string points at '{database}'. Staging only.")
        self.label = label
        self._client = MongoClient(uri, appname="vp-sanity-check", serverSelectionTimeoutMS=15000)
        self._db = self._client.get_default_database()

    def find_one(self, collection: str, query: Dict[str, Any], projection: Optional[Dict] = None, sort=None):
        return self._db[collection].find_one(query, projection, sort=sort)

    def find(self, collection: str, query: Dict[str, Any], projection: Optional[Dict] = None) -> List[Dict]:
        return list(self._db[collection].find(query, projection))

    def aggregate(self, collection: str, pipeline: List[Dict]) -> List[Dict]:
        return list(self._db[collection].aggregate(pipeline, allowDiskUse=False))

    def close(self):
        self._client.close()


def ObjectId(value: str):
    from bson import ObjectId as _ObjectId  # comes with pymongo; imported late so tests run without it

    return _ObjectId(value)


def use_case_filter(use_case_id: str) -> Dict[str, Any]:
    # Stored as an ObjectId; a string match is kept for the odd document written by hand.
    return {"$in": [ObjectId(use_case_id), use_case_id]}


def fetch_reports(db: ReadOnlyDb, use_case_id: str, period_label: str) -> List[Dict]:
    """Every report for the use case and period; a multi-client use case has one per client."""
    return db.find(REPORTS, {"use_case_id": use_case_filter(use_case_id), "period_label": period_label}, REPORT_PROJECTION)


def fetch_publisher_metrics(db: ReadOnlyDb, use_case_id: str, period_label: str) -> List[Dict]:
    """Raw publisher cards; the conversion fields are resolved in Python exactly as Backstage does in Mongo."""
    return db.find(
        METRICS,
        {"type": "Publisher", "use_case_id": ObjectId(use_case_id), "period_label": period_label},
        {
            "affiliate": 1,
            "affiliate_url": 1,
            "is_hidden": 1,
            "removed_from_dashboard": 1,
            "auto_qa_fixed_metrics": 1,
            "fixed_metrics": 1,
            "performance_metrics.monthly_conversions": 1,
            "fixed_scraping_metrics.competitor_conversion_share": 1,
            "consumer_behavior.competitor_conversion_share": 1,
        },
    )


def fetch_use_case(db: ReadOnlyDb, use_case_id: str) -> Optional[Dict]:
    return db.find_one(USE_CASES, {"_id": ObjectId(use_case_id)}, USE_CASE_PROJECTION)
