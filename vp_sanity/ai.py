"""AI commissions, computed exactly as Backstage builds the v2 Partnerize payload.

Source of truth: backstage/apps/server/src/features/vantage-point/partnerize-body.query-helpers.ts
(buildV2PartnerizeBody) and affiliate-use-case-metrics.service.ts (buildPublisherConversionStages).

    AI(publisher) = round_half_up(TOTAL x INDEX x PUBLISHER_SHARE x CLIENT_SHARE)
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Set, Union

from . import config

HALF_UP_TOLERANCE = 1e-9


def round_half_up(value: float) -> int:
    return int(math.floor(value + 0.5 + HALF_UP_TOLERANCE))


def norm(value: Optional[str]) -> str:
    return (value or "").strip().lower()


def client_keys(clients: Union[str, Iterable[str]]) -> Set[str]:
    """The client as a set of normalised names. A dashboard can bill several brands together (Rue La La & Gilt)."""
    if isinstance(clients, str):
        clients = [clients]
    return {norm(name) for name in clients if norm(name)}


def mongo_truthy(value: Any) -> bool:
    """Truthiness as Mongo's $cond sees it: only missing, null, false and 0 are false (an empty array is true)."""
    if value is None or value is False:
        return False
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value == 0:
        return False
    return True


def first_truthy(*values: Any) -> Any:
    for value in values[:-1]:
        if mongo_truthy(value):
            return value
    return values[-1]


def finite_or_zero(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) else 0.0


def _get(doc: Optional[Dict], *path: str) -> Any:
    for key in path:
        if not isinstance(doc, dict):
            return None
        doc = doc.get(key)
    return doc


def mongo_round(value: float) -> int:
    # Mongo's $round rounds half to even, as Python's round does.
    return int(round(value))


@dataclass
class Card:
    affiliate: str
    affiliate_url: Optional[str]
    resolved_monthly_conversions: float
    client_monthly_conversions: float
    hidden: bool


def resolve_cards(metric_docs: List[Dict], clients: Union[str, Iterable[str]]) -> List[Card]:
    keys = client_keys(clients)
    cards: List[Card] = []
    for doc in metric_docs:
        if not doc.get("affiliate"):
            continue
        resolved = first_truthy(
            _get(doc, "auto_qa_fixed_metrics", "monthly_conversions"),
            _get(doc, "fixed_metrics", "monthly_conversions"),
            _get(doc, "performance_metrics", "monthly_conversions"),
        )
        shares = first_truthy(
            _get(doc, "auto_qa_fixed_metrics", "competitor_conversion_share"),
            _get(doc, "fixed_metrics", "competitor_conversion_share"),
            _get(doc, "fixed_scraping_metrics", "competitor_conversion_share"),
            _get(doc, "consumer_behavior", "competitor_conversion_share"),
        )
        resolved_number = finite_or_zero(resolved)
        # One value per brand (the first entry with its name), each rounded as Backstage rounds it, then added.
        client_values: Dict[str, Any] = {}
        for entry in shares or []:
            if isinstance(entry, dict) and norm(entry.get("name")) in keys:
                client_values.setdefault(norm(entry.get("name")), entry.get("value"))
        client_conversions = sum(mongo_round(resolved_number * finite_or_zero(value) / 100) for value in client_values.values())
        cards.append(
            Card(
                affiliate=doc["affiliate"],
                affiliate_url=doc.get("affiliate_url"),
                resolved_monthly_conversions=resolved_number,
                client_monthly_conversions=float(client_conversions),
                hidden=doc.get("is_hidden") is True or doc.get("removed_from_dashboard") is True,
            )
        )
    return cards


@dataclass
class PublisherRow:
    affiliate: str
    is_affiliate: bool
    publisher_share: float
    client_share: float
    ai_raw: float
    ai: int
    last_click: float  # the publisher card's client conversions (tracked, last click)
    in_payload: bool


@dataclass
class AiResult:
    total: float
    index: float
    rows: List[PublisherRow] = field(default_factory=list)

    @property
    def publisher_rows(self) -> List[PublisherRow]:
        return [row for row in self.rows if row.is_affiliate]

    @property
    def sum_ai(self) -> int:
        """What the payload pays: AI summed over publishers, as Backstage's summary does."""
        return sum(row.ai for row in self.publisher_rows)

    @property
    def share_term(self) -> float:
        """Sum of PUBLISHER_SHARE x CLIENT_SHARE over the publishers that earn AI."""
        return sum(row.publisher_share * row.client_share for row in self.publisher_rows if row.ai_raw > 0)


def _is_share(value: float) -> bool:
    return 0 <= value <= 1


def compute_ai(report: Dict, cards: List[Card], clients: Union[str, Iterable[str]]) -> AiResult:
    """AI per publisher. Several client brands billed together: their CLIENT_SHAREs are added before rounding."""
    keys = client_keys(clients)
    visible = [card for card in cards if not card.hidden]
    visible_keys = {norm(card.affiliate) for card in visible}
    hidden_keys = {norm(card.affiliate) for card in cards if card.hidden and norm(card.affiliate) not in visible_keys}

    total = sum(card.resolved_monthly_conversions or 0 for card in visible)
    index = finite_or_zero(report.get("soft_affiliation_index"))

    cards_by_key: Dict[str, Card] = {}
    for card in visible:
        cards_by_key.setdefault(norm(card.affiliate), card)

    share_by_pair: Dict[tuple, float] = {}
    for entry in report.get("competitor_affiliation_per_affiliate") or []:
        if norm(entry.get("competitor")) in keys:
            pair = (norm(entry.get("affiliate")), norm(entry.get("competitor")))
            share_by_pair.setdefault(pair, finite_or_zero(entry.get("soft_affiliation_share")))
    client_share_by_key: Dict[str, float] = {}
    for (affiliate, _), share in share_by_pair.items():
        client_share_by_key[affiliate] = client_share_by_key.get(affiliate, 0.0) + share

    items: Dict[str, Dict] = {}
    for item in report.get("soft_affiliation_table") or []:
        items.setdefault(norm(item.get("affiliate")), item)

    result = AiResult(total=total, index=index)
    for key, item in items.items():
        if key in hidden_keys:
            continue
        publisher_share = finite_or_zero(item.get("soft_affiliation_share"))
        client_share = client_share_by_key.get(key, 0.0)
        factors = [total, index, publisher_share, client_share]
        valid = _is_share(publisher_share) and _is_share(client_share)
        ai_raw = math.prod(factors) if valid and all(f > 0 for f in factors) else 0.0
        ai = round_half_up(ai_raw)
        card = cards_by_key.get(key)
        is_affiliate = item.get("is_affiliate") is True
        result.rows.append(
            PublisherRow(
                affiliate=item.get("affiliate") or key,
                is_affiliate=is_affiliate,
                publisher_share=publisher_share,
                client_share=client_share,
                ai_raw=ai_raw,
                ai=ai,
                last_click=card.client_monthly_conversions if card else 0.0,
                in_payload=is_affiliate and ai >= config.MIN_AI_CONVERSIONS,
            )
        )
    return result
