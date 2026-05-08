"""
Rich terminal dashboard for the Congressional Trade Tracker.
"""

from __future__ import annotations

from datetime import datetime, date
from typing import Optional

from rich.console import Console
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich import box

from .portfolio import Portfolio, Position
from .scorer import PoliticianScore
from .signals import Signal

console = Console()

_SIGNAL_COLORS = {
    "CLUSTER":   "bright_magenta",
    "SMART":     "bright_cyan",
    "COMMITTEE": "bright_yellow",
}

_GRADE_COLORS = {
    "A+": "bright_green",
    "A":  "green",
    "B":  "yellow",
    "C":  "orange3",
    "D":  "red",
    "?":  "dim",
}


def _pct(v: float, color: bool = True) -> Text:
    sign = "+" if v >= 0 else ""
    t = Text(f"{sign}{v:.2f}%")
    if color:
        t.stylize("green" if v >= 0 else "red")
    return t


def _dollar(v: float, color: bool = False) -> Text:
    t = Text(f"${v:,.2f}")
    if color:
        t.stylize("green" if v >= 0 else "red")
    return t


def _range_str(lo: int, hi: int) -> str:
    def fmt(n: int) -> str:
        if n >= 1_000_000:
            return f"${n/1_000_000:.1f}M"
        if n >= 1_000:
            return f"${n/1_000:.0f}K"
        return f"${n}"
    return f"{fmt(lo)}–{fmt(hi)}"


# ── Signals table ────────────────────────────────────────────────────────────

def build_signals_table(signals: list[Signal]) -> Table:
    t = Table(
        title="[bold]Active Signals[/bold]  [dim](score-ranked)[/dim]",
        box=box.SIMPLE_HEAD,
        show_footer=False,
        expand=True,
    )
    t.add_column("Score", style="bold", justify="right", width=7)
    t.add_column("Type", width=10)
    t.add_column("Ticker", style="bold cyan", width=7)
    t.add_column("Price", justify="right", width=9)
    t.add_column("Day%", justify="right", width=8)
    t.add_column("Signal Detail", no_wrap=False)
    t.add_column("Buyers", width=30)
    t.add_column("Amt Range", width=14)
    t.add_column("Last Trade", width=11)

    for sig in signals:
        color = _SIGNAL_COLORS.get(sig.signal_type, "white")
        type_text = Text(sig.signal_type, style=f"bold {color}")

        # Find the matching position for price (populated later; show N/A if missing)
        price_str = "N/A"
        day_str = Text("N/A")

        buyers_str = ", ".join(sig.buyers[:3])
        if len(sig.buyers) > 3:
            buyers_str += f" +{len(sig.buyers)-3}"

        score_bar = _score_bar(sig.score)

        t.add_row(
            score_bar,
            type_text,
            sig.ticker,
            price_str,
            day_str,
            sig.description,
            buyers_str,
            _range_str(sig.total_amount_low, sig.total_amount_high),
            sig.latest_tx_date.strftime("%Y-%m-%d"),
        )
    return t


def build_signals_table_with_prices(
    signals: list[Signal],
    prices: dict[str, dict[str, float]],
) -> Table:
    t = Table(
        title="[bold white]Active Signals[/bold white]  [dim](score-ranked, ~15min delayed)[/dim]",
        box=box.SIMPLE_HEAD,
        expand=True,
    )
    t.add_column("Score", justify="right", width=8)
    t.add_column("Type",  width=10)
    t.add_column("Ticker", style="bold cyan", width=7)
    t.add_column("Price",  justify="right", width=9)
    t.add_column("Day %",  justify="right", width=8)
    t.add_column("Signal", no_wrap=False, min_width=40)
    t.add_column("Buyers", width=28)
    t.add_column("Amt Range", width=14)
    t.add_column("Last Trade", width=11)

    for sig in signals:
        color = _SIGNAL_COLORS.get(sig.signal_type, "white")
        type_text = Text(sig.signal_type, style=f"bold {color}")

        p = prices.get(sig.ticker, {})
        cur = p.get("current", 0.0)
        prev = p.get("prev_close", 0.0)
        price_str = f"${cur:.2f}" if cur else "N/A"
        day_pct = ((cur - prev) / prev * 100) if prev else 0.0
        day_text = _pct(day_pct) if cur else Text("N/A", style="dim")

        buyers_str = ", ".join(sig.buyers[:3])
        if len(sig.buyers) > 3:
            buyers_str += f" [dim]+{len(sig.buyers)-3}[/dim]"

        t.add_row(
            _score_bar(sig.score),
            type_text,
            sig.ticker,
            price_str,
            day_text,
            sig.description,
            buyers_str,
            _range_str(sig.total_amount_low, sig.total_amount_high),
            sig.latest_tx_date.strftime("%Y-%m-%d"),
        )
    return t


# ── Portfolio table ──────────────────────────────────────────────────────────

def build_portfolio_table(portfolio: Portfolio) -> Table:
    has_mirror = portfolio.mirror_capital > 0
    t = Table(
        title=(
            f"[bold white]Mirror Portfolio[/bold white]  "
            f"[dim]Capital: ${portfolio.mirror_capital:,.0f}[/dim]"
        ) if has_mirror else "[bold white]Signal Portfolio[/bold white]",
        box=box.SIMPLE_HEAD,
        expand=True,
    )
    t.add_column("Ticker", style="bold cyan", width=7)
    t.add_column("Price",  justify="right", width=9)
    t.add_column("Day %",  justify="right", width=8)
    t.add_column("Signal", width=10)

    if has_mirror:
        t.add_column("Shares",  justify="right", width=8)
        t.add_column("Cost",    justify="right", width=10)
        t.add_column("Value",   justify="right", width=10)
        t.add_column("P&L",     justify="right", width=10)
        t.add_column("P&L %",   justify="right", width=8)
        t.add_column("Weight",  justify="right", width=7)

    total_value = portfolio.total_mirror_value
    for pos in portfolio.sorted_positions("score"):
        color = _SIGNAL_COLORS.get(pos.signal_type, "white")
        cur = pos.current_price
        price_str = f"${cur:.2f}" if cur else "N/A"
        day_text = _pct(pos.day_change_pct) if cur else Text("N/A", style="dim")
        sig_text = Text(pos.signal_type, style=f"{color}")

        row = [pos.ticker, price_str, day_text, sig_text]

        if has_mirror:
            weight = (pos.mirror_current_value / total_value * 100) if total_value else 0
            row += [
                f"{pos.mirror_shares:.4f}",
                _dollar(pos.mirror_cost),
                _dollar(pos.mirror_current_value),
                _dollar(pos.mirror_pnl, color=True),
                _pct(pos.mirror_pnl_pct),
                f"{weight:.1f}%",
            ]
        t.add_row(*row)

    if has_mirror:
        t.add_section()
        total_pnl = portfolio.total_mirror_pnl
        total_pnl_pct = portfolio.total_mirror_pnl_pct
        t.add_row(
            "[bold]TOTAL[/bold]", "", "", "",
            "",
            _dollar(portfolio.mirror_capital),
            _dollar(total_value),
            _dollar(total_pnl, color=True),
            _pct(total_pnl_pct),
            "100%",
        )
    return t


# ── Leaderboard table ────────────────────────────────────────────────────────

def build_leaderboard_table(scores: list[PoliticianScore], top_n: int = 20) -> Table:
    t = Table(
        title="[bold white]Politician Leaderboard[/bold white]  [dim](by confidence score)[/dim]",
        box=box.SIMPLE_HEAD,
        expand=True,
    )
    t.add_column("Rank", justify="right", width=5)
    t.add_column("Grade", justify="center", width=6)
    t.add_column("Name", width=24)
    t.add_column("Chamber", width=8)
    t.add_column("Trades", justify="right", width=7)
    t.add_column("Win Rate", justify="right", width=9)
    t.add_column("Avg Alpha", justify="right", width=10)
    t.add_column("Avg Ret", justify="right", width=9)
    t.add_column("Confidence", justify="right", width=11)

    for i, s in enumerate(scores[:top_n], 1):
        grade_color = _GRADE_COLORS.get(s.grade, "white")
        t.add_row(
            str(i),
            Text(s.grade, style=f"bold {grade_color}"),
            s.name,
            s.chamber.capitalize(),
            str(s.n_trades),
            f"{s.win_rate_60d:.0%}",
            _pct(s.avg_alpha_60d * 100, color=True),
            _pct(s.avg_return_60d * 100, color=True),
            f"{s.confidence:.4f}",
        )
    return t


# ── Header ───────────────────────────────────────────────────────────────────

def build_header(
    n_signals: int,
    n_politicians: int,
    mirror_capital: float,
    last_refresh: Optional[datetime] = None,
) -> Panel:
    now = last_refresh or datetime.now()
    capital_str = f"  •  Mirror Capital: [bold green]${mirror_capital:,.0f}[/bold green]" if mirror_capital else ""
    text = (
        f"[bold white]Congressional Trade Tracker[/bold white]  "
        f"[dim]Prices ~15min delayed  •  "
        f"{n_signals} signals  •  "
        f"{n_politicians} politicians scored{capital_str}  •  "
        f"Last refresh: {now.strftime('%H:%M:%S')}[/dim]"
    )
    return Panel(text, box=box.HORIZONTALS, style="on black")


# ── Score bar ────────────────────────────────────────────────────────────────

def _score_bar(score: float) -> Text:
    filled = int(score / 10)
    bar = "█" * filled + "░" * (10 - filled)
    color = "bright_green" if score >= 70 else "yellow" if score >= 40 else "red"
    return Text(f"{score:.0f} {bar}", style=color)


# ── Single-pass render (non-Live) ────────────────────────────────────────────

def render_snapshot(
    signals: list[Signal],
    scores: list[PoliticianScore],
    portfolio: Portfolio,
    prices: dict[str, dict[str, float]],
    show_leaderboard: bool = False,
) -> None:
    console.print(build_header(len(signals), len(scores), portfolio.mirror_capital))
    console.print()
    console.print(build_signals_table_with_prices(signals, prices))
    console.print()
    if portfolio.mirror_capital > 0:
        console.print(build_portfolio_table(portfolio))
        console.print()
    if show_leaderboard:
        console.print(build_leaderboard_table(scores))
