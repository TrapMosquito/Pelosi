"""
Real-time price fetching via yfinance (~15-min delayed on free tier).

For true real-time prices a paid data feed would be needed; this is noted
in the dashboard header so the user is always aware.
"""

from __future__ import annotations

import logging
import time

import yfinance as yf

logger = logging.getLogger(__name__)

_BATCH_SIZE = 20


def fetch_prices(tickers: list[str]) -> dict[str, dict[str, float]]:
    """
    Returns {ticker: {"current": float, "prev_close": float}}.
    Falls back to 0.0 on failure.
    """
    results: dict[str, dict[str, float]] = {}
    clean = list({t.strip().upper() for t in tickers if t.strip()})

    for i in range(0, len(clean), _BATCH_SIZE):
        batch = clean[i : i + _BATCH_SIZE]
        _fetch_batch(batch, results)
        if i + _BATCH_SIZE < len(clean):
            time.sleep(0.3)

    # Enrich with intraday fast_info quotes
    _enrich_intraday(results)
    return results


def _fetch_batch(tickers: list[str], out: dict[str, dict[str, float]]) -> None:
    try:
        data = yf.download(
            tickers=" ".join(tickers),
            period="2d",
            interval="1d",
            group_by="ticker",
            auto_adjust=True,
            progress=False,
            threads=True,
        )
        for ticker in tickers:
            try:
                closes = (
                    data["Close"]
                    if len(tickers) == 1
                    else data[ticker]["Close"]
                )
                closes = closes.dropna()
                if len(closes) >= 2:
                    prev_close = float(closes.iloc[-2])
                    current = float(closes.iloc[-1])
                elif len(closes) == 1:
                    prev_close = current = float(closes.iloc[-1])
                else:
                    prev_close = current = 0.0
                out[ticker] = {"current": current, "prev_close": prev_close}
            except Exception as e:
                logger.debug("Price parse error %s: %s", ticker, e)
                out[ticker] = {"current": 0.0, "prev_close": 0.0}
    except Exception as e:
        logger.warning("Batch download failed: %s", e)
        for t in tickers:
            out[t] = {"current": 0.0, "prev_close": 0.0}


def _enrich_intraday(prices: dict[str, dict[str, float]]) -> None:
    """Replace daily close with the most recent intraday price via fast_info."""
    for ticker in list(prices.keys()):
        try:
            info = yf.Ticker(ticker).fast_info
            cur = float(info.last_price or 0)
            prev = float(info.previous_close or 0)
            if cur > 0:
                prices[ticker]["current"] = cur
            if prev > 0:
                prices[ticker]["prev_close"] = prev
        except Exception:
            pass
