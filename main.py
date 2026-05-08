#!/usr/bin/env python3
"""
Congressional Trade Tracker
============================
Surfaces high-conviction trade signals from public STOCK Act disclosures.

Usage:
    python main.py                          # snapshot with defaults
    python main.py --capital 10000          # mirror $10,000 across signals
    python main.py --watch 60               # live-refresh every 60 seconds
    python main.py --leaderboard            # show politician rankings
    python main.py --top 10                 # show only top 10 signals
    python main.py --refresh-scores         # force re-score (clears cache)
    python main.py --years 2                # only use last 2 years of data

All data is from public congressional STOCK Act filings.
Prices are ~15 minutes delayed (yfinance free tier).
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(
    level=logging.WARNING,
    format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
)
logger = logging.getLogger(__name__)


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Congressional Trade Tracker — follow smart-money signals",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    p.add_argument(
        "--capital", "-c",
        type=float,
        default=float(os.getenv("MIRROR_CAPITAL", 0)),
        metavar="USD",
        help="Capital to mirror in USD (default: 0 = display only)",
    )
    p.add_argument(
        "--watch", "-w",
        type=int,
        default=0,
        metavar="SECONDS",
        help="Refresh interval in seconds for live mode (0 = single snapshot)",
    )
    p.add_argument(
        "--top", "-n",
        type=int,
        default=int(os.getenv("TOP_SIGNALS", 25)),
        metavar="N",
        help="Number of top signals to display (default: 25)",
    )
    p.add_argument(
        "--years",
        type=int,
        default=3,
        metavar="N",
        help="Years of disclosure history to use (default: 3)",
    )
    p.add_argument(
        "--min-trades",
        type=int,
        default=5,
        metavar="N",
        help="Minimum trades required to score a politician (default: 5)",
    )
    p.add_argument(
        "--cluster-min",
        type=int,
        default=3,
        metavar="N",
        help="Minimum cluster size to generate a CLUSTER signal (default: 3)",
    )
    p.add_argument(
        "--lookback",
        type=int,
        default=90,
        metavar="DAYS",
        help="Signal lookback window in days (default: 90)",
    )
    p.add_argument(
        "--leaderboard", "-l",
        action="store_true",
        help="Show politician leaderboard",
    )
    p.add_argument(
        "--refresh-scores",
        action="store_true",
        help="Force re-scoring (ignore cached scores)",
    )
    p.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Verbose logging",
    )
    return p.parse_args()


def run_once(args: argparse.Namespace) -> None:
    from tracker.fetcher import fetch_all_disclosures
    from tracker.scorer import score_politicians, invalidate_cache
    from tracker.signals import detect_signals
    from tracker.portfolio import Portfolio
    from tracker.prices import fetch_prices
    from tracker.display import render_snapshot, console

    if args.refresh_scores:
        invalidate_cache()

    console.print("[dim]Fetching congressional disclosures...[/dim]")
    disclosures = fetch_all_disclosures(limit_years=args.years)
    if not disclosures:
        console.print("[red]No disclosures found. Check your network connection.[/red]")
        sys.exit(1)

    console.print(f"[dim]Scoring politicians ({len(disclosures)} disclosures)...[/dim]")
    scores = score_politicians(disclosures, min_trades=args.min_trades)
    if not scores:
        console.print("[yellow]No politicians met the minimum trade threshold.[/yellow]")

    console.print("[dim]Detecting signals...[/dim]")
    signals = detect_signals(
        disclosures,
        scores,
        cluster_min_buyers=args.cluster_min,
        lookback_days=args.lookback,
    )
    signals = signals[: args.top]

    if not signals:
        console.print("[yellow]No signals detected with current parameters.[/yellow]")

    console.print("[dim]Fetching prices...[/dim]")
    tickers = [s.ticker for s in signals]
    prices = fetch_prices(tickers)

    portfolio = Portfolio(mirror_capital=args.capital)
    portfolio.build(signals)
    portfolio.apply_prices(prices)

    console.clear()
    render_snapshot(
        signals=signals,
        scores=scores,
        portfolio=portfolio,
        prices=prices,
        show_leaderboard=args.leaderboard,
    )


def run_watch(args: argparse.Namespace) -> None:
    from tracker.display import console
    interval = args.watch
    console.print(f"[dim]Live mode — refreshing every {interval}s. Press Ctrl+C to exit.[/dim]")
    try:
        while True:
            run_once(args)
            console.print(f"\n[dim]Next refresh in {interval}s...[/dim]")
            time.sleep(interval)
    except KeyboardInterrupt:
        console.print("\n[dim]Exited.[/dim]")


def main() -> None:
    args = _parse_args()

    if args.verbose:
        logging.getLogger().setLevel(logging.INFO)
        logging.getLogger("tracker").setLevel(logging.INFO)

    if args.watch > 0:
        run_watch(args)
    else:
        run_once(args)


if __name__ == "__main__":
    main()
