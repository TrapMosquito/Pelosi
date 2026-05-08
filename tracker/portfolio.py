"""
Portfolio engine: builds a composite "smart money" portfolio from signals.

When mirror_capital is set, the engine allocates proportionally so you can see
exactly how many shares to buy to mirror the signal-weighted portfolio.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Optional

from .signals import Signal

logger = logging.getLogger(__name__)


@dataclass
class Position:
    ticker: str
    signal: Signal

    # Filled in by price layer
    current_price: float = 0.0
    prev_close: float = 0.0

    # Mirror fields (your money)
    mirror_shares: float = 0.0
    mirror_cost: float = 0.0      # capital allocated to this position

    @property
    def signal_score(self) -> float:
        return self.signal.score

    @property
    def signal_type(self) -> str:
        return self.signal.signal_type

    @property
    def mirror_current_value(self) -> float:
        return self.mirror_shares * self.current_price

    @property
    def mirror_pnl(self) -> float:
        return self.mirror_current_value - self.mirror_cost

    @property
    def mirror_pnl_pct(self) -> float:
        if self.mirror_cost == 0:
            return 0.0
        return (self.mirror_pnl / self.mirror_cost) * 100

    @property
    def day_change(self) -> float:
        return self.current_price - self.prev_close

    @property
    def day_change_pct(self) -> float:
        if self.prev_close == 0:
            return 0.0
        return (self.day_change / self.prev_close) * 100

    @property
    def latest_buy_date(self) -> date:
        return self.signal.latest_tx_date

    @property
    def buyers(self) -> list[str]:
        return self.signal.buyers


class Portfolio:
    def __init__(self, mirror_capital: float = 0.0):
        self.mirror_capital = mirror_capital
        self.positions: dict[str, Position] = {}
        self.last_updated: Optional[date] = None

    def build(self, signals: list[Signal]) -> None:
        self.positions.clear()
        for sig in signals:
            self.positions[sig.ticker] = Position(
                ticker=sig.ticker,
                signal=sig,
            )
        self.last_updated = date.today()
        logger.info("Portfolio built: %d signal-driven positions", len(self.positions))

    def apply_prices(self, prices: dict[str, dict[str, float]]) -> None:
        for ticker, pos in self.positions.items():
            p = prices.get(ticker, {})
            pos.current_price = p.get("current", 0.0)
            pos.prev_close = p.get("prev_close", 0.0)

        if self.mirror_capital > 0:
            self._allocate_mirror()

    def _allocate_mirror(self) -> None:
        """
        Allocate mirror_capital proportionally to signal score.
        Higher-scored signals get more capital.
        """
        total_score = sum(p.signal_score for p in self.positions.values())
        if total_score == 0:
            return

        for pos in self.positions.values():
            weight = pos.signal_score / total_score
            allocated = self.mirror_capital * weight
            pos.mirror_cost = allocated
            if pos.current_price > 0:
                pos.mirror_shares = allocated / pos.current_price
            else:
                pos.mirror_shares = 0.0

    @property
    def total_mirror_value(self) -> float:
        return sum(p.mirror_current_value for p in self.positions.values())

    @property
    def total_mirror_pnl(self) -> float:
        return self.total_mirror_value - self.mirror_capital

    @property
    def total_mirror_pnl_pct(self) -> float:
        if self.mirror_capital == 0:
            return 0.0
        return (self.total_mirror_pnl / self.mirror_capital) * 100

    def sorted_positions(self, by: str = "score") -> list[Position]:
        key_map = {
            "score":  lambda p: p.signal_score,
            "value":  lambda p: p.mirror_current_value,
            "pnl":    lambda p: p.mirror_pnl,
            "day":    lambda p: p.day_change_pct,
            "ticker": lambda p: p.ticker,
        }
        reverse = by != "ticker"
        return sorted(self.positions.values(), key=key_map.get(by, key_map["score"]), reverse=reverse)
