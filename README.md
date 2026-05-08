# Congressional Trade Tracker

Surfaces high-conviction trade signals from public STOCK Act disclosures across
the entire U.S. Congress (House + Senate).

## How it works

1. **Fetches** all congressional stock disclosures from public House/Senate STOCK Act filings
2. **Scores** every politician by their historical trade performance vs the S&P 500
3. **Detects** three signal types:
   - `CLUSTER` — 3+ politicians bought the same stock within 30 days
   - `SMART` — trade by a top-grade (A/A+) outperformer
   - `COMMITTEE` — politician bought a stock in a sector they oversee on committee
4. **Ranks** signals 0–100 and (optionally) allocates your mirror capital proportionally

## Scoring methodology

For every disclosed BUY by each politician, the scorer:
- Fetches the stock price on `transaction_date` and 30/60/90 days later
- Computes excess return (alpha) vs SPY over the same window
- `confidence = win_rate × avg_alpha_60d × log(n_trades + 1)`

Scores are cached for 12 hours to avoid redundant API calls.

## Setup

```bash
pip install -r requirements.txt
cp .env.example .env   # optional: set MIRROR_CAPITAL, REFRESH_INTERVAL
```

## Usage

```bash
# Single snapshot
python main.py

# Mirror $10,000 across top signals
python main.py --capital 10000

# Live dashboard, refreshing every 60 seconds
python main.py --capital 10000 --watch 60

# Show politician leaderboard
python main.py --leaderboard

# Top 15 signals only, last 2 years of data
python main.py --top 15 --years 2

# Force re-score (ignore 12-hour cache)
python main.py --refresh-scores
```

## Data sources

- House disclosures: House Stock Watcher (aggregates public House STOCK Act PDFs)
- Senate disclosures: Senate Stock Watcher (aggregates public Senate STOCK Act PDFs)
- Prices: yfinance (~15-minute delayed on free tier)

> **Note:** Prices are ~15 minutes delayed. All trade data is from public government
> disclosures. This tool is for informational purposes only and does not constitute
> financial advice.
