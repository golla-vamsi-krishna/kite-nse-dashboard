# Kite & Market Heatmaps

A minimal, **strictly read-only**, zero-dependency local dashboard for Zerodha Kite users combining your live portfolio with zero-scroll Indian and US market heatmaps.

- **Portfolio tab:** Net worth, total/day P&L, available cash, holdings, and open positions directly from your local [`kite` CLI](https://github.com/zerodha/kite-cli) session.
- **Heatmap tab (zero-scroll Squarified Treemap):**
  - **India (live via Kite):** `Nifty 50`, `Next 50`, and `Nifty 500` grouped by NSE's **12 Macro-Economic Sectors → 20 Industries**. Inside `Nifty 500`, Nifty 50 stocks are marked with an amber border and Next 50 with a cyan border.
  - **US (live via Yahoo Finance):** `S&P 100` (111 S&P 500 bellwethers across 11 official GICS Sectors, with Dow 30 marked in amber) and `Dow 30`.
  - **Click any sector** to zoom in, toggle **Market Cap / Equal Size**, and hover any tile for range and sector details.
- **Global Cues strip:** `SPX`, `NDX`, `DJI`, `ES`, `NQ`, `US VIX`, `US 10Y`, `USD/INR`, `Crude`, and `Gold`.

## Safety & Privacy

- **Strictly read-only:** `src/kite_nse_dashboard/kite_client.py` enforces an explicit read-only command allowlist and blocks all order, GTT, alert, `--confirm`, and raw request commands.
- **No secrets in repo:** Your Zerodha login session stays in `kite`'s own local config directory (outside this repo). Local portfolio snapshots and caches under `data/*.json` are gitignored.

## Quickstart

1. **Install & log in to Zerodha Kite CLI** (optional if you only want US heatmaps & global cues):
   ```bash
   # Install from https://github.com/zerodha/kite-cli
   kite auth login
   ```
   *(Zerodha resets sessions daily around 6:00 AM IST.)*

2. **Run the dashboard** (Python 3.9+, zero third-party packages required):
   ```bash
   python3 scripts/server.py
   ```

3. **Open:** `http://127.0.0.1:8765`

## Data Sources

- **Portfolio & India live quotes:** Local Zerodha `kite` CLI (your own session).
- **India constituents & sector hierarchy:** Public NSE index lists under `data/universes/nse_official/`.
- **US constituents & global macro cues:** Public S&P 500 constituent list (`data/universes/us_official/sp500.csv`) and Yahoo Finance's open chart endpoint.

## Disclaimer

For informational and educational use only — not financial or investment advice.
