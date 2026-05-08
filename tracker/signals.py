"""
Signal detection: surfaces high-conviction trade opportunities.

Three signal types:
  1. CLUSTER  — 3+ politicians all bought the same stock within 30 days
  2. SMART    — trade by a top-scored (grade A/A+) politician
  3. COMMITTEE— politician trades a stock in a sector they oversee

Signals are scored 0-100 and sorted by score descending.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from collections import defaultdict
from typing import Optional

from .fetcher import Disclosure
from .scorer import PoliticianScore

# Map ticker prefixes / known symbols to broad sectors
# Extend as needed; used for committee-overlap detection
_SECTOR_MAP: dict[str, str] = {
    # Defense
    "LMT": "Defense", "RTX": "Defense", "NOC": "Defense", "BA": "Defense",
    "GD": "Defense", "HII": "Defense", "L3H": "Defense", "LDOS": "Defense",
    # Tech
    "NVDA": "Technology", "AMD": "Technology", "INTC": "Technology",
    "MSFT": "Technology", "AAPL": "Technology", "GOOGL": "Technology",
    "GOOG": "Technology", "META": "Technology", "CRM": "Technology",
    "AMZN": "Technology", "TSLA": "Technology", "NFLX": "Technology",
    "ORCL": "Technology", "IBM": "Technology", "QCOM": "Technology",
    "AVGO": "Technology", "TXN": "Technology", "MU": "Technology",
    # Health / Pharma
    "JNJ": "Health", "PFE": "Pharma", "MRNA": "Pharma", "BNTX": "Pharma",
    "LLY": "Pharma", "ABBV": "Pharma", "BMY": "Pharma", "GILD": "Health",
    "UNH": "Health", "HCA": "Health", "CVS": "Health", "CI": "Health",
    # Finance
    "JPM": "Finance", "BAC": "Finance", "WFC": "Finance", "GS": "Finance",
    "MS": "Finance", "C": "Finance", "BLK": "Finance", "V": "Finance",
    "MA": "Finance", "AXP": "Finance",
    # Energy
    "XOM": "Energy", "CVX": "Energy", "COP": "Energy", "SLB": "Energy",
    "EOG": "Energy", "PSX": "Energy", "VLO": "Energy",
    # Telecom
    "T": "Telecom", "VZ": "Telecom", "TMUS": "Telecom",
}

# Known committee assignments per politician (subset; extend as needed)
_COMMITTEE_MAP: dict[str, list[str]] = {
    # House
    "Nancy Pelosi":          ["Appropriations"],
    "Michael McCaul":        ["Foreign Affairs", "Science, Space, and Technology"],
    "Austin Scott":          ["Armed Services"],
    "Ro Khanna":             ["Armed Services", "Science, Space, and Technology"],
    "Pete Sessions":         ["Financial Services"],
    "Brian Higgins":         ["Ways and Means"],
    "Josh Gottheimer":       ["Financial Services"],
    "Abigail Spanberger":    ["Agriculture", "Foreign Affairs"],
    "Dan Crenshaw":          ["Homeland Security", "Armed Services"],
    "Tommy Tuberville":      ["Armed Services", "Health"],
    "Bill Hagerty":          ["Banking", "Foreign Relations"],
    "Mark Kelly":            ["Armed Services", "Commerce"],
    "Shelley Capito":        ["Environment and Public Works", "Commerce"],
    "John Hoeven":           ["Agriculture", "Energy and Natural Resources"],
    "Dianne Feinstein":      ["Intelligence", "Judiciary"],
    "Richard Burr":          ["Intelligence", "Health"],
    "David Perdue":          ["Agriculture", "Banking"],
    "Kelly Loeffler":        ["Agriculture", "Banking"],
}

_COMMITTEE_SECTOR_OVERLAP: dict[str, list[str]] = {
    "Armed Services":               ["Defense"],
    "Financial Services":           ["Finance"],
    "Banking":                      ["Finance"],
    "Intelligence":                 ["Technology", "Defense"],
    "Science, Space, and Technology": ["Technology"],
    "Commerce":                     ["Technology", "Telecom"],
    "Health":                       ["Health", "Pharma"],
    "HELP":                         ["Health", "Pharma"],
    "Energy and Commerce":          ["Energy", "Health", "Telecom"],
    "Energy and Natural Resources": ["Energy"],
    "Agriculture":                  ["Energy"],
    "Appropriations":               ["Defense"],
    "Foreign Affairs":              ["Defense"],
    "Foreign Relations":            ["Defense"],
}


@dataclass
class Signal:
    signal_type: str          # "CLUSTER" | "SMART" | "COMMITTEE"
    ticker: str
    score: float              # 0–100
    description: str
    disclosures: list[Disclosure]
    politician_scores: list[PoliticianScore] = field(default_factory=list)
    detected_date: date = field(default_factory=date.today)

    @property
    def latest_tx_date(self) -> date:
        return max(d.transaction_date for d in self.disclosures)

    @property
    def total_amount_low(self) -> int:
        return sum(d.amount_low for d in self.disclosures)

    @property
    def total_amount_high(self) -> int:
        return sum(d.amount_high for d in self.disclosures)

    @property
    def buyers(self) -> list[str]:
        seen: set[str] = set()
        result = []
        for d in self.disclosures:
            if d.representative not in seen:
                seen.add(d.representative)
                result.append(d.representative)
        return result


def detect_signals(
    disclosures: list[Disclosure],
    scores: list[PoliticianScore],
    top_n_politicians: int = 20,
    cluster_window_days: int = 30,
    cluster_min_buyers: int = 3,
    lookback_days: int = 90,
) -> list[Signal]:
    """Detect all signal types and return sorted by score descending."""
    score_map = {s.name: s for s in scores}
    top_politicians = {s.name for s in scores[:top_n_politicians]}

    cutoff = date.today() - timedelta(days=lookback_days)
    recent = [d for d in disclosures if d.transaction_date >= cutoff and d.is_buy]

    signals: list[Signal] = []
    signals.extend(_detect_clusters(recent, score_map, cluster_window_days, cluster_min_buyers))
    signals.extend(_detect_smart_money(recent, top_politicians, score_map))
    signals.extend(_detect_committee_overlap(recent, score_map))

    # Deduplicate: if same ticker appears in multiple signal types, merge
    signals = _deduplicate(signals)
    signals.sort(key=lambda s: s.score, reverse=True)
    return signals


def _detect_clusters(
    recent: list[Disclosure],
    score_map: dict[str, PoliticianScore],
    window: int,
    min_buyers: int,
) -> list[Signal]:
    """Find stocks that multiple politicians bought within the same time window."""
    signals = []
    by_ticker: dict[str, list[Disclosure]] = defaultdict(list)
    for d in recent:
        by_ticker[d.ticker].append(d)

    for ticker, trades in by_ticker.items():
        trades.sort(key=lambda d: d.transaction_date)
        # Sliding window: find any window of `window` days with >= min_buyers unique buyers
        for i, anchor in enumerate(trades):
            window_end = anchor.transaction_date + timedelta(days=window)
            window_trades = [
                t for t in trades[i:]
                if t.transaction_date <= window_end
            ]
            unique_buyers = {t.representative for t in window_trades}
            if len(unique_buyers) >= min_buyers:
                pol_scores = [score_map[b] for b in unique_buyers if b in score_map]
                avg_confidence = (
                    sum(s.confidence for s in pol_scores) / len(pol_scores)
                    if pol_scores else 0
                )
                # Score: base 50 + 10 per extra buyer + up to 30 for smart-money confidence
                score = min(100, 50 + (len(unique_buyers) - min_buyers) * 10 + avg_confidence * 300)
                signals.append(Signal(
                    signal_type="CLUSTER",
                    ticker=ticker,
                    score=score,
                    description=(
                        f"{len(unique_buyers)} politicians bought within {window} days "
                        f"(${anchor.transaction_date} – {window_end})"
                    ),
                    disclosures=window_trades,
                    politician_scores=pol_scores,
                ))
                break   # one cluster signal per ticker

    return signals


def _detect_smart_money(
    recent: list[Disclosure],
    top_politicians: set[str],
    score_map: dict[str, PoliticianScore],
) -> list[Signal]:
    """Flag any recent trade by a top-scored politician."""
    signals = []
    by_ticker: dict[str, list[Disclosure]] = defaultdict(list)
    for d in recent:
        if d.representative in top_politicians:
            by_ticker[d.ticker].append(d)

    for ticker, trades in by_ticker.items():
        pol_scores = [
            score_map[t.representative]
            for t in trades
            if t.representative in score_map
        ]
        if not pol_scores:
            continue
        best = max(pol_scores, key=lambda s: s.confidence)
        # Score: confidence × 400 capped at 90, so A+ politicians score ~85-90
        score = min(90, best.confidence * 400)
        signals.append(Signal(
            signal_type="SMART",
            ticker=ticker,
            score=score,
            description=(
                f"Top-ranked {best.grade}-grade politician "
                f"{best.name} bought (win rate {best.win_rate_60d:.0%}, "
                f"avg alpha {best.avg_alpha_60d:+.1%})"
            ),
            disclosures=trades,
            politician_scores=pol_scores,
        ))
    return signals


def _detect_committee_overlap(
    recent: list[Disclosure],
    score_map: dict[str, PoliticianScore],
) -> list[Signal]:
    """Flag trades where the politician sits on an oversight committee for that sector."""
    signals = []
    for d in recent:
        sector = _SECTOR_MAP.get(d.ticker)
        if sector is None:
            continue
        committees = _COMMITTEE_MAP.get(d.representative, [])
        overlap = [
            c for c in committees
            if sector in _COMMITTEE_SECTOR_OVERLAP.get(c, [])
        ]
        if not overlap:
            continue
        ps = score_map.get(d.representative)
        conf = ps.confidence if ps else 0
        score = min(85, 40 + len(overlap) * 15 + conf * 200)
        grade = ps.grade if ps else "?"
        signals.append(Signal(
            signal_type="COMMITTEE",
            ticker=d.ticker,
            score=score,
            description=(
                f"{d.representative} ({grade}) bought {d.ticker} ({sector}) — "
                f"sits on: {', '.join(overlap)}"
            ),
            disclosures=[d],
            politician_scores=[ps] if ps else [],
        ))
    return signals


def _deduplicate(signals: list[Signal]) -> list[Signal]:
    """Keep highest-scored signal per ticker; merge descriptions."""
    best: dict[str, Signal] = {}
    for s in signals:
        key = s.ticker
        if key not in best or s.score > best[key].score:
            best[key] = s
    return list(best.values())
