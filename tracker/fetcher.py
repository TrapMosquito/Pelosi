"""
Fetches all congressional stock disclosures (House + Senate STOCK Act filings).

House data: House Stock Watcher S3 aggregate
Senate data: Senate Stock Watcher S3 aggregate
Both are derived from public government disclosure PDFs.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Optional

import requests

logger = logging.getLogger(__name__)

_HOUSE_URL = (
    "https://house-stock-watcher-data.s3-us-west-2.amazonaws.com"
    "/data/all_transactions.json"
)
_SENATE_URL = (
    "https://senate-stock-watcher-data.s3-us-west-2.amazonaws.com"
    "/aggregate/all_transactions.json"
)

# Known committee assignments (ticker sector → committee names)
# Used to flag committee-overlap trades as higher conviction
COMMITTEE_SECTORS: dict[str, list[str]] = {
    "Technology": ["Science, Space, and Technology", "Commerce", "Intelligence"],
    "Defense": ["Armed Services", "Defense"],
    "Finance": ["Financial Services", "Banking", "Finance"],
    "Health": ["Energy and Commerce", "Health", "HELP"],
    "Energy": ["Energy and Commerce", "Energy and Natural Resources"],
    "Pharma": ["Health", "HELP", "Energy and Commerce"],
    "Telecom": ["Commerce", "Science, Space, and Technology"],
}


@dataclass
class Disclosure:
    transaction_date: date
    disclosure_date: date
    ticker: str
    asset_description: str
    transaction_type: str       # normalized: "buy" | "sell_full" | "sell_partial"
    amount_low: int
    amount_high: int
    amount_mid: int
    representative: str
    chamber: str                # "house" | "senate"
    district: str
    cap_gains_over_200: bool
    filed_late: bool
    comment: str = ""

    @property
    def is_buy(self) -> bool:
        return self.transaction_type == "buy"

    @property
    def is_full_sale(self) -> bool:
        return self.transaction_type == "sell_full"

    @property
    def is_partial_sale(self) -> bool:
        return self.transaction_type == "sell_partial"

    @property
    def days_to_disclose(self) -> int:
        return (self.disclosure_date - self.transaction_date).days


_AMOUNT_MAP: list[tuple[str, tuple[int, int]]] = [
    ("over $50,000,000",            (50_000_001, 100_000_000)),
    ("$25,000,001 - $50,000,000",   (25_000_001, 50_000_000)),
    ("$5,000,001 - $25,000,000",    (5_000_001,  25_000_000)),
    ("$1,000,001 - $5,000,000",     (1_000_001,  5_000_000)),
    ("$500,001 - $1,000,000",       (500_001,    1_000_000)),
    ("$250,001 - $500,000",         (250_001,    500_000)),
    ("$100,001 - $250,000",         (100_001,    250_000)),
    ("$50,001 - $100,000",          (50_001,     100_000)),
    ("$15,001 - $50,000",           (15_001,     50_000)),
    ("$1,001 - $15,000",            (1_001,      15_000)),
    ("$1,001 -",                    (1_001,      15_000)),
]


def _parse_amount(raw: str) -> tuple[int, int]:
    norm = raw.strip().lower()
    for key, bounds in _AMOUNT_MAP:
        if key.lower() in norm:
            return bounds
    try:
        val = int(raw.replace("$", "").replace(",", "").strip())
        return (val, val)
    except ValueError:
        return (0, 0)


def _parse_date(raw: str) -> Optional[date]:
    if not raw:
        return None
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%Y/%m/%d", "%d-%b-%Y"):
        try:
            return datetime.strptime(raw.strip(), fmt).date()
        except ValueError:
            continue
    return None


def _normalize_tx_type(raw: str) -> str:
    r = raw.strip().lower()
    if "purchase" in r or "buy" in r or "exchange" in r:
        return "buy"
    if "full" in r:
        return "sell_full"
    if "partial" in r:
        return "sell_partial"
    if "sale" in r or "sell" in r:
        return "sell_full"
    return "other"


def _normalize_name(raw: str) -> str:
    """Return 'Firstname Lastname' format."""
    raw = raw.strip()
    if "," in raw:
        parts = [p.strip() for p in raw.split(",", 1)]
        return f"{parts[1]} {parts[0]}"
    return raw


def _fetch_json(url: str) -> list[dict]:
    resp = requests.get(url, timeout=30)
    resp.raise_for_status()
    return resp.json()


def fetch_all_disclosures(limit_years: int = 3) -> list[Disclosure]:
    """
    Download House + Senate disclosures and return all trades.
    Filters out non-stock assets (options, bonds, mutual funds).
    """
    cutoff = date.today().replace(year=date.today().year - limit_years)
    disclosures: list[Disclosure] = []

    sources = [
        (_HOUSE_URL, "house"),
        (_SENATE_URL, "senate"),
    ]

    for url, chamber in sources:
        try:
            logger.info("Fetching %s disclosures...", chamber)
            rows = _fetch_json(url)
            logger.info("  %d raw records from %s", len(rows), chamber)
            parsed = _parse_rows(rows, chamber, cutoff)
            disclosures.extend(parsed)
            logger.info("  %d valid trades from %s", len(parsed), chamber)
        except Exception as e:
            logger.warning("Failed to fetch %s data: %s", chamber, e)

    disclosures.sort(key=lambda d: d.transaction_date)
    logger.info("Total disclosures: %d across both chambers", len(disclosures))
    return disclosures


def _parse_rows(rows: list[dict], chamber: str, cutoff: date) -> list[Disclosure]:
    out = []
    for row in rows:
        ticker = row.get("ticker", "").strip().upper()
        # Skip non-equity tickers
        if not ticker or ticker in {"--", "N/A", ""} or len(ticker) > 5:
            continue
        # Skip if it looks like an options contract or fund
        desc = row.get("asset_description", "").lower()
        if any(k in desc for k in ["put", "call", "option", "fund", "etf note", "bond", "treasury"]):
            continue

        tx_date = _parse_date(row.get("transaction_date", ""))
        disc_date = _parse_date(row.get("disclosure_date", ""))
        if tx_date is None or tx_date < cutoff:
            continue

        tx_type = _normalize_tx_type(row.get("type", row.get("transaction_type", "")))
        if tx_type == "other":
            continue

        lo, hi = _parse_amount(row.get("amount", ""))
        if lo == 0 and hi == 0:
            continue

        rep = _normalize_name(row.get("representative", row.get("senator", "")))
        if not rep:
            continue

        out.append(
            Disclosure(
                transaction_date=tx_date,
                disclosure_date=disc_date or tx_date,
                ticker=ticker,
                asset_description=row.get("asset_description", ""),
                transaction_type=tx_type,
                amount_low=lo,
                amount_high=hi,
                amount_mid=(lo + hi) // 2,
                representative=rep,
                chamber=chamber,
                district=row.get("district", ""),
                cap_gains_over_200=bool(row.get("cap_gains_over_200_usd", False)),
                filed_late=bool(row.get("filed_late", False)),
                comment=row.get("comment", ""),
            )
        )
    return out
