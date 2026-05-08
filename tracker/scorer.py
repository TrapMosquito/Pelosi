"""
Scores every politician's historical trade performance.

Methodology:
  - For each disclosed BUY, fetch the price on transaction_date and 30/60/90 days later
  - Compute return at each horizon vs SPY benchmark return over the same period
  - Alpha = trade_return - spy_return  (excess return over market)
  - Win rate = % of trades with positive alpha at 60-day horizon
  - Confidence score = win_rate * avg_alpha_60d * log(n_trades + 1)
    (penalizes politicians with too few trades)

Scores are cached to disk to avoid re-fetching prices on every run.
"""

from __future__ import annotations

import json
import logging
import math
import os
import time
from dataclasses import dataclass, asdict
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

import yfinance as yf
import pandas as pd

from .fetcher import Disclosure

logger = logging.getLogger(__name__)

CACHE_PATH = Path(os.getenv("CACHE_DIR", ".cache")) / "scores.json"
CACHE_MAX_AGE_HOURS = 12

HORIZONS = [30, 60, 90]   # days after trade to measure return


@dataclass
class TradeResult:
    ticker: str
    tx_date: str           # ISO date string
    amount_mid: int
    ret_30d: Optional[float]
    ret_60d: Optional[float]
    ret_90d: Optional[float]
    spy_30d: Optional[float]
    spy_60d: Optional[float]
    spy_90d: Optional[float]

    @property
    def alpha_60d(self) -> Optional[float]:
        if self.ret_60d is None or self.spy_60d is None:
            return None
        return self.ret_60d - self.spy_60d


@dataclass
class PoliticianScore:
    name: str
    chamber: str
    n_trades: int
    win_rate_60d: float        # % trades that beat SPY at 60-day horizon
    avg_alpha_60d: float       # average excess return vs SPY
    avg_return_60d: float      # raw average 60-day return
    confidence: float          # composite score  (higher = better signal)
    total_amount_mid: int      # total $ disclosed (proxy for conviction)
    trade_results: list[TradeResult]

    @property
    def grade(self) -> str:
        if self.confidence >= 0.15:
            return "A+"
        if self.confidence >= 0.10:
            return "A"
        if self.confidence >= 0.07:
            return "B"
        if self.confidence >= 0.04:
            return "C"
        return "D"


# ── Price helpers ────────────────────────────────────────────────────────────

_price_cache: dict[str, pd.Series] = {}


def _get_price_series(ticker: str) -> pd.Series:
    """Return a daily close series for the last 3 years, cached in memory."""
    if ticker not in _price_cache:
        try:
            df = yf.download(
                ticker,
                period="3y",
                interval="1d",
                auto_adjust=True,
                progress=False,
            )
            if df.empty:
                _price_cache[ticker] = pd.Series(dtype=float)
            else:
                _price_cache[ticker] = df["Close"].squeeze()
        except Exception as e:
            logger.debug("Price fetch failed for %s: %s", ticker, e)
            _price_cache[ticker] = pd.Series(dtype=float)
    return _price_cache[ticker]


def _price_on_or_after(series: pd.Series, target: date) -> Optional[float]:
    """Return the closing price on target date or the next available trading day."""
    if series.empty:
        return None
    target_ts = pd.Timestamp(target)
    future = series[series.index >= target_ts]
    if future.empty:
        return None
    return float(future.iloc[0])


def _return_between(series: pd.Series, start: date, end: date) -> Optional[float]:
    p0 = _price_on_or_after(series, start)
    p1 = _price_on_or_after(series, end)
    if p0 is None or p1 is None or p0 == 0:
        return None
    return (p1 - p0) / p0


# ── Scoring ──────────────────────────────────────────────────────────────────

def score_politicians(
    disclosures: list[Disclosure],
    min_trades: int = 5,
) -> list[PoliticianScore]:
    """
    Group disclosures by politician, score each by historical performance.
    Returns list sorted by confidence score descending.
    """
    cached = _load_cache()
    if cached is not None:
        logger.info("Loaded scores from cache (%d politicians)", len(cached))
        return cached

    logger.info("Scoring politicians — fetching historical prices (this takes a minute)...")

    spy_series = _get_price_series("SPY")

    # Group buys by politician
    by_rep: dict[str, list[Disclosure]] = {}
    for d in disclosures:
        if not d.is_buy:
            continue
        by_rep.setdefault(d.representative, []).append(d)

    scores: list[PoliticianScore] = []
    total = len(by_rep)

    for idx, (rep, trades) in enumerate(by_rep.items()):
        if len(trades) < min_trades:
            continue

        chamber = trades[0].chamber
        results: list[TradeResult] = []
        today = date.today()

        # Prefetch all tickers for this politician in one batch
        tickers_needed = list({d.ticker for d in trades})
        for t in tickers_needed:
            _get_price_series(t)       # warm the cache
            time.sleep(0.05)           # gentle rate limiting

        for d in trades:
            series = _get_price_series(d.ticker)
            tx = d.transaction_date

            rets = {}
            spy_rets = {}
            for h in HORIZONS:
                end = tx + timedelta(days=h)
                if end > today:
                    rets[h] = None
                    spy_rets[h] = None
                else:
                    rets[h] = _return_between(series, tx, end)
                    spy_rets[h] = _return_between(spy_series, tx, end)

            results.append(TradeResult(
                ticker=d.ticker,
                tx_date=tx.isoformat(),
                amount_mid=d.amount_mid,
                ret_30d=rets[30],
                ret_60d=rets[60],
                ret_90d=rets[90],
                spy_30d=spy_rets[30],
                spy_60d=spy_rets[60],
                spy_90d=spy_rets[90],
            ))

        # Only score on trades where 60d return is measurable
        scorable = [r for r in results if r.alpha_60d is not None]
        if len(scorable) < min_trades:
            continue

        alphas = [r.alpha_60d for r in scorable]
        rets_60 = [r.ret_60d for r in scorable if r.ret_60d is not None]

        win_rate = sum(1 for a in alphas if a > 0) / len(alphas)
        avg_alpha = sum(alphas) / len(alphas)
        avg_ret = sum(rets_60) / len(rets_60) if rets_60 else 0.0

        # Confidence: win_rate × avg_alpha × log-dampened sample size
        confidence = win_rate * avg_alpha * math.log(len(scorable) + 1)

        scores.append(PoliticianScore(
            name=rep,
            chamber=chamber,
            n_trades=len(results),
            win_rate_60d=win_rate,
            avg_alpha_60d=avg_alpha,
            avg_return_60d=avg_ret,
            confidence=confidence,
            total_amount_mid=sum(d.amount_mid for d in trades),
            trade_results=results,
        ))

        if (idx + 1) % 10 == 0:
            logger.info("  Scored %d / %d politicians...", idx + 1, total)

    scores.sort(key=lambda s: s.confidence, reverse=True)
    _save_cache(scores)
    return scores


# ── Cache ────────────────────────────────────────────────────────────────────

def _load_cache() -> Optional[list[PoliticianScore]]:
    if not CACHE_PATH.exists():
        return None
    age_hours = (time.time() - CACHE_PATH.stat().st_mtime) / 3600
    if age_hours > CACHE_MAX_AGE_HOURS:
        logger.info("Score cache is %.1f hours old — refreshing", age_hours)
        return None
    try:
        with open(CACHE_PATH) as f:
            raw = json.load(f)
        scores = []
        for item in raw:
            trade_results = [TradeResult(**tr) for tr in item.pop("trade_results", [])]
            scores.append(PoliticianScore(**item, trade_results=trade_results))
        return scores
    except Exception as e:
        logger.warning("Cache load failed: %s", e)
        return None


def _save_cache(scores: list[PoliticianScore]) -> None:
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    try:
        data = []
        for s in scores:
            d = asdict(s)
            data.append(d)
        with open(CACHE_PATH, "w") as f:
            json.dump(data, f)
        logger.info("Scores cached to %s", CACHE_PATH)
    except Exception as e:
        logger.warning("Cache save failed: %s", e)


def invalidate_cache() -> None:
    if CACHE_PATH.exists():
        CACHE_PATH.unlink()
        logger.info("Score cache invalidated")
