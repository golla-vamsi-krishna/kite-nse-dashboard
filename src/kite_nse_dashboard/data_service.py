"""Read-only data service for the Kite + NSE + US Market Heatmap Dashboard.

Provides:
- Live Zerodha Kite portfolio (holdings, open positions, available cash)
- Zero-scroll Nifty 50 / Next 50 / Nifty 500 heatmap (NSE 12 Macro Sectors -> 20 Industries)
- Zero-scroll US S&P 100 / Dow 30 heatmap (official GICS Sectors)
- Live US & global macro cues strip (SPX, NDX, DJI, ES, NQ, VIX, 10Y, USD/INR, Crude, Gold)

No trading functions exist in this module. All runtime snapshots are cached
locally under `data/` (gitignored).
"""

from __future__ import annotations

import concurrent.futures
import csv
import json
import re
import time
import urllib.parse
import urllib.request
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List

from .kite_client import run_kite_json

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "data"
PORTFOLIO_CACHE = DATA_DIR / "portfolio_cache.json"
NIFTY_HM_CACHE = DATA_DIR / "nifty_heatmap_cache.json"
US_HM_CACHE = DATA_DIR / "us_heatmap_cache.json"

UNIVERSES_DIR = DATA_DIR / "universes"
NSE_OFFICIAL_DIR = UNIVERSES_DIR / "nse_official"
NIFTY50_CSV = UNIVERSES_DIR / "nifty50.csv"
NIFTY500_CSV = UNIVERSES_DIR / "nifty500.csv"
SP500_CSV = UNIVERSES_DIR / "us_official" / "sp500.csv"

NSE_INDUSTRY_TO_MACRO = {
    "Financial Services": "Financial Services",
    "Information Technology": "Information Technology",
    "Healthcare": "Healthcare",
    "Fast Moving Consumer Goods": "FMCG",
    "Oil Gas & Consumable Fuels": "Energy",
    "Power": "Utilities",
    "Telecommunication": "Telecommunication",
    "Services": "Services",
    "Diversified": "Diversified",
    "Capital Goods": "Industrials",
    "Construction": "Industrials",
    "Chemicals": "Commodities",
    "Construction Materials": "Commodities",
    "Metals & Mining": "Commodities",
    "Automobile and Auto Components": "Consumer Discretionary",
    "Consumer Durables": "Consumer Discretionary",
    "Consumer Services": "Consumer Discretionary",
    "Media Entertainment & Publication": "Consumer Discretionary",
    "Realty": "Consumer Discretionary",
    "Textiles": "Consumer Discretionary",
}

DOW30_SYMBOLS = {
    "AAPL", "AMGN", "AMZN", "AXP", "BA", "CAT", "CRM", "CSCO", "CVX", "DIS",
    "GS", "HD", "HON", "IBM", "JNJ", "JPM", "KO", "MCD", "MMM", "MRK",
    "MSFT", "NKE", "NVDA", "PG", "SHW", "TRV", "UNH", "V", "VZ", "WMT",
}

US_TOP_WEIGHTS = {
    "NVDA": 3400, "AAPL": 3300, "MSFT": 3100, "AMZN": 2200, "GOOGL": 2100, "META": 1550, "AVGO": 1050,
    "TSLA": 1050, "BRK-B": 1000, "WMT": 750, "LLY": 740, "JPM": 700, "V": 640, "MA": 490, "XOM": 480,
    "COST": 440, "ORCL": 430, "NFLX": 420, "HD": 390, "PG": 390, "JNJ": 380, "ABBV": 330, "BAC": 340,
    "CRM": 300, "CVX": 280, "KO": 280, "MRK": 270, "TMUS": 270, "CSCO": 245, "WFC": 245, "PEP": 230,
    "ACN": 230, "ABT": 220, "MCD": 215, "IBM": 215, "LIN": 215, "ADBE": 210, "PM": 210, "GE": 205,
    "TMO": 205, "AXP": 200, "NOW": 200, "ISRG": 195, "QCOM": 190, "MS": 195, "CAT": 190, "GS": 190,
    "TXN": 185, "DIS": 185, "VZ": 175, "INTU": 175, "AMD": 180, "AMGN": 165, "SPGI": 165, "PGR": 160,
    "RTX": 165, "UNH": 480, "BKNG": 160, "DHR": 160, "BLK": 155, "T": 160, "LOW": 145, "HON": 145,
    "BSX": 145, "SYK": 145, "C": 145, "PFE": 145, "ETN": 135, "NEE": 150, "BA": 130, "UNP": 145,
    "TJX": 135, "COP": 130, "SCHW": 140, "DE": 125, "ANET": 130, "VRTX": 115, "LMT": 115, "CB": 115,
    "ADP": 120, "PLTR": 170, "PANW": 125, "GILD": 120, "BMY": 115, "SO": 95, "DUK": 90, "MMC": 110,
    "SBUX": 110, "MU": 110, "MDLZ": 85, "INTC": 95, "NKE": 115, "SHW": 95, "MMM": 78, "TRV": 60,
    "CMCSA": 145, "UPS": 105, "KLAC": 95, "LRCX": 95, "AMAT": 140, "CRWD": 95, "UBER": 150, "APP": 110,
    "ICE": 95, "PLD": 105, "AMT": 95, "EQIX": 88, "WELL": 85, "CEG": 80, "VST": 55, "FCX": 62, "NEM": 50,
}

_GLOBAL_CACHE: Dict[str, Any] = {"ts": 0.0, "data": None}
_US_HM_CACHE: Dict[str, Any] = {"ts": 0.0, "data": None}


def _to_float(val: Any, default: float = 0.0) -> float:
    if val is None:
        return default
    s = str(val).strip().replace(",", "").replace("%", "")
    if not s or s in ("-", "NA", "N/A", "None", "null"):
        return default
    try:
        return float(s)
    except ValueError:
        return default


def _is_tbill(symbol: str) -> bool:
    s = (symbol or "").upper()
    return s.endswith("-TB") or bool(re.match(r"^(91|182|364)TB\d{6}$", s))


def _tbill_maturity(symbol: str) -> str | None:
    if not _is_tbill(symbol):
        return None
    digits = symbol.upper().replace("-TB", "")[-6:]
    if len(digits) == 6 and digits.isdigit():
        try:
            return date(2000 + int(digits[4:6]), int(digits[2:4]), int(digits[0:2])).isoformat()
        except ValueError:
            return None
    return None


def _index_quote(quotes: Dict[str, Any], key: str) -> Dict[str, Any]:
    q = quotes.get(key) or {}
    ohlc = q.get("ohlc") or {}
    ltp = float(q.get("last_price") or 0.0)
    prev = float(ohlc.get("close") or 0.0)
    chg = ltp - prev if (ltp and prev) else 0.0
    chg_pct = (chg / prev * 100.0) if (ltp and prev) else 0.0
    return {"ltp": round(ltp, 2), "change": round(chg, 2), "change_pct": round(chg_pct, 2)}


def fetch_portfolio(use_cache_only: bool = False) -> Dict[str, Any]:
    """Fetch holdings, open positions, cash, and live market header from Kite CLI."""
    if use_cache_only and PORTFOLIO_CACHE.exists():
        return json.loads(PORTFOLIO_CACHE.read_text(encoding="utf-8"))

    kite_live = True
    kite_error = None
    try:
        holdings_raw = run_kite_json(["portfolio", "holdings"]) or []
        positions_raw = run_kite_json(["portfolio", "positions"]) or {}
        margins_raw = run_kite_json(["user", "margins"]) or {}
    except Exception as exc:
        kite_live = False
        kite_error = str(exc)
        if PORTFOLIO_CACHE.exists():
            cached = json.loads(PORTFOLIO_CACHE.read_text(encoding="utf-8"))
            cached["kite_live"] = False
            cached["kite_error"] = kite_error
            return cached
        return {
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S IST"),
            "kite_live": False,
            "kite_error": kite_error,
            "market": {"nifty50": {"ltp": 0, "change_pct": 0}, "india_vix": {"ltp": 0, "change_pct": 0}},
            "summary": {
                "net_worth": 0, "holdings_val": 0, "positions_val": 0,
                "available_cash": 0, "total_pnl": 0, "day_pnl": 0,
            },
            "holdings": [],
            "positions": [],
        }

    quote_keys = {"NSE:NIFTY 50", "NSE:INDIA VIX"}
    for h in holdings_raw:
        quote_keys.add(f"{h.get('exchange', 'NSE')}:{h['tradingsymbol']}")
    for p in positions_raw.get("net", []):
        if p.get("quantity", 0) != 0:
            quote_keys.add(f"{p.get('exchange', 'NFO')}:{p['tradingsymbol']}")

    try:
        quotes = run_kite_json(["market", "quote", *sorted(quote_keys)]) or {}
    except Exception:
        quotes = {}

    eq_margin = margins_raw.get("equity") or {}
    avail_cash = float(
        (eq_margin.get("available") or {}).get("live_balance")
        or (eq_margin.get("available") or {}).get("cash")
        or 0.0
    )

    today = date.today()
    holdings: List[Dict[str, Any]] = []
    holdings_val = holdings_cost = holdings_day_pnl = 0.0

    for h in holdings_raw:
        sym = h["tradingsymbol"]
        qty = float(h.get("quantity") or 0)
        avg = float(h.get("average_price") or 0)
        ltp = float(h.get("last_price") or 0)
        cost = qty * avg
        val = qty * ltp
        pnl = val - cost
        pnl_pct = (pnl / cost * 100.0) if cost else 0.0
        day_chg_pct = float(h.get("day_change_percentage") or 0.0)
        day_chg = float(h.get("day_change") or 0.0) * qty
        is_tb = _is_tbill(sym)
        mat_date = _tbill_maturity(sym) if is_tb else None
        days_left = max(0, (date.fromisoformat(mat_date) - today).days) if mat_date else None

        holdings_cost += cost
        holdings_val += val
        if not is_tb:
            holdings_day_pnl += day_chg

        holdings.append({
            "symbol": sym,
            "exchange": h.get("exchange", "NSE"),
            "qty": int(qty) if qty.is_integer() else qty,
            "avg": round(avg, 2),
            "ltp": round(ltp, 2),
            "cost": round(cost, 2),
            "val": round(val, 2),
            "pnl": round(pnl, 2),
            "pnl_pct": round(pnl_pct, 2),
            "day_chg_pct": round(day_chg_pct, 2),
            "is_tbill": is_tb,
            "maturity_date": mat_date,
            "days_left": days_left,
            "maturity_val": round(qty * 100.0, 2) if is_tb else None,
        })

    positions: List[Dict[str, Any]] = []
    pos_val = pos_pnl = pos_m2m = 0.0
    for p in positions_raw.get("net", []):
        qty = int(p.get("quantity") or 0)
        if qty == 0:
            continue
        sym = p["tradingsymbol"]
        avg = float(p.get("average_price") or 0.0)
        ltp = float(p.get("last_price") or 0.0)
        cost = abs(qty) * avg
        val = abs(qty) * ltp
        pnl = float(p.get("pnl") or (qty * (ltp - avg)))
        m2m = float(p.get("m2m") or 0.0)
        pnl_pct = (pnl / cost * 100.0) if cost else 0.0

        pos_val += val
        pos_pnl += pnl
        pos_m2m += m2m

        positions.append({
            "symbol": sym,
            "exchange": p.get("exchange", "NFO"),
            "product": p.get("product", ""),
            "qty": qty,
            "avg": round(avg, 2),
            "ltp": round(ltp, 2),
            "cost": round(cost, 2),
            "val": round(val, 2),
            "pnl": round(pnl, 2),
            "pnl_pct": round(pnl_pct, 2),
            "m2m": round(m2m, 2),
        })

    net_worth = holdings_val + pos_val + avail_cash
    total_pnl = (holdings_val - holdings_cost) + pos_pnl
    day_pnl = holdings_day_pnl + pos_m2m

    payload = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S IST"),
        "kite_live": kite_live,
        "kite_error": kite_error,
        "market": {
            "nifty50": _index_quote(quotes, "NSE:NIFTY 50"),
            "india_vix": _index_quote(quotes, "NSE:INDIA VIX"),
        },
        "summary": {
            "net_worth": round(net_worth, 2),
            "holdings_val": round(holdings_val, 2),
            "positions_val": round(pos_val, 2),
            "available_cash": round(avail_cash, 2),
            "total_pnl": round(total_pnl, 2),
            "day_pnl": round(day_pnl, 2),
        },
        "holdings": holdings,
        "positions": positions,
    }
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    PORTFOLIO_CACHE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def fetch_nifty_heatmap() -> Dict[str, Any]:
    """Fetch live Nifty 50 / Next 50 / 500 heatmap via Kite CLI (cached fallback)."""
    def _load_official(name: str) -> List[Dict[str, str]]:
        p = NSE_OFFICIAL_DIR / name
        if not p.exists():
            return []
        with p.open(newline="", encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))

    off_50 = _load_official("ind_nifty50list.csv")
    off_n50 = _load_official("ind_niftynext50list.csv")
    off_500 = _load_official("ind_nifty500list.csv")

    set_50 = {(r.get("Symbol") or "").strip() for r in off_50 if r.get("Symbol")}
    set_n50 = {(r.get("Symbol") or "").strip() for r in off_n50 if r.get("Symbol")} - set_50

    user_meta: Dict[str, Dict[str, Any]] = {}
    for csv_path in (NIFTY500_CSV, NIFTY50_CSV):
        if csv_path.exists():
            with csv_path.open(newline="", encoding="utf-8-sig") as f:
                for r in csv.DictReader(f):
                    sym = (r.get("Instrument") or "").strip()
                    if sym and sym not in user_meta:
                        user_meta[sym] = {
                            "sector": (r.get("Sector") or "Other").strip(),
                            "mcap_cr": round(_to_float(r.get("Market Cap (Cr)")), 1),
                        }

    meta: List[Dict[str, Any]] = []
    for r in off_500:
        sym = (r.get("Symbol") or "").strip()
        if not sym:
            continue
        ind = (r.get("Industry") or "Other").strip()
        macro = NSE_INDUSTRY_TO_MACRO.get(ind, ind)
        tier = "50" if sym in set_50 else ("next50" if sym in set_n50 else "500")
        um = user_meta.get(sym, {})
        meta.append({
            "symbol": sym,
            "name": (r.get("Company Name") or sym).strip(),
            "tier": tier,
            "macro_sector": macro,
            "nse_industry": ind,
            "sector": um.get("sector") or ind,
            "mcap_cr": um.get("mcap_cr", 0.0),
        })

    if not meta:
        raise RuntimeError("Official NSE Nifty 500 list not found under data/universes/nse_official/")

    keys_all = ["NSE:NIFTY 50", "NSE:INDIA VIX"] + [f"NSE:{m['symbol']}" for m in meta]
    kite_live = True
    kite_error = None
    quotes: Dict[str, Any] = {}
    try:
        for i in range(0, len(keys_all), 250):
            res = run_kite_json(["market", "quote", *keys_all[i : i + 250]])
            if isinstance(res, dict):
                quotes.update(res)
    except Exception as exc:
        kite_live = False
        kite_error = str(exc)
        if NIFTY_HM_CACHE.exists():
            cached = json.loads(NIFTY_HM_CACHE.read_text(encoding="utf-8"))
            cached["kite_live"] = False
            cached["source"] = "Cached"
            cached["kite_error"] = kite_error
            return cached

    stocks_out: List[Dict[str, Any]] = []
    for m in meta:
        q = quotes.get(f"NSE:{m['symbol']}") or {}
        ohlc = q.get("ohlc") or {}
        ltp = float(q.get("last_price") or 0.0)
        prev = float(ohlc.get("close") or 0.0)
        chg_pct = ((ltp - prev) / prev * 100.0) if (ltp and prev) else 0.0
        vwap = float(q.get("average_price") or 0.0)
        vol = int(q.get("volume") or 0)
        turnover_cr = round((vol * vwap) / 1e7, 1) if (vol and vwap) else 0.0
        stocks_out.append({
            **m,
            "ltp": round(ltp, 2),
            "change_pct": round(chg_pct, 2),
            "high": round(float(ohlc.get("high") or ltp), 2),
            "low": round(float(ohlc.get("low") or ltp), 2),
            "turnover_cr": turnover_cr,
        })

    stocks_out.sort(key=lambda x: -x["mcap_cr"])
    payload = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S IST"),
        "kite_live": kite_live,
        "source": "Kite Live" if kite_live else "Cached",
        "kite_error": kite_error,
        "nifty50": _index_quote(quotes, "NSE:NIFTY 50"),
        "india_vix": _index_quote(quotes, "NSE:INDIA VIX"),
        "stocks": stocks_out,
    }
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    NIFTY_HM_CACHE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def fetch_global_cues(ttl_seconds: int = 60) -> Dict[str, Any]:
    """Fetch key US & global macro cues via Yahoo Finance's open chart API."""
    now = time.time()
    if _GLOBAL_CACHE["data"] and (now - _GLOBAL_CACHE["ts"]) < ttl_seconds:
        return _GLOBAL_CACHE["data"]

    specs = [
        ("SPX", "^GSPC"), ("NDX", "^IXIC"), ("DJI", "^DJI"),
        ("ES", "ES=F"), ("NQ", "NQ=F"), ("VIX", "^VIX"),
        ("10Y", "^TNX"), ("INR", "USDINR=X"), ("OIL", "CL=F"), ("GLD", "GC=F"),
    ]

    def _one(spec: tuple[str, str]) -> Dict[str, Any]:
        code, sym = spec
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?interval=1d&range=2d"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(req, timeout=7) as r:
                raw = json.loads(r.read().decode("utf-8"))
            mt = raw["chart"]["result"][0]["meta"]
            price = mt.get("regularMarketPrice")
            prev = mt.get("chartPreviousClose") or mt.get("previousClose")
            chg_pct = ((price - prev) / prev * 100.0) if (price and prev) else 0.0
            return {"code": code, "price": round(float(price), 2) if price is not None else None, "change_pct": round(float(chg_pct), 2)}
        except Exception:
            return {"code": code, "price": None, "change_pct": 0.0}

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        items = list(ex.map(_one, specs))

    payload = {"generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S IST"), "items": items}
    _GLOBAL_CACHE["ts"] = now
    _GLOBAL_CACHE["data"] = payload
    return payload


def fetch_us_heatmap(ttl_seconds: int = 120) -> Dict[str, Any]:
    """Fetch live/latest US S&P 100 + Dow 30 stocks with official GICS Sectors."""
    now = time.time()
    if _US_HM_CACHE["data"] and (now - _US_HM_CACHE["ts"]) < ttl_seconds:
        return _US_HM_CACHE["data"]

    meta_map: Dict[str, Dict[str, Any]] = {}
    if SP500_CSV.exists():
        with SP500_CSV.open(newline="", encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                sym = (r.get("Symbol") or "").strip().replace(".", "-")
                if sym in US_TOP_WEIGHTS or sym in DOW30_SYMBOLS:
                    meta_map[sym] = {
                        "symbol": sym,
                        "name": (r.get("Security") or sym).strip(),
                        "macro_sector": (r.get("GICS Sector") or "Other").strip(),
                        "nse_industry": (r.get("GICS Sub-Industry") or "Other").strip(),
                        "sector": (r.get("GICS Sub-Industry") or "Other").strip(),
                        "is_dow": sym in DOW30_SYMBOLS,
                        "weight": float(US_TOP_WEIGHTS.get(sym, 80)),
                    }

    items_meta = list(meta_map.values())
    if not items_meta:
        raise RuntimeError("US S&P 500 constituents CSV not found under data/universes/us_official/")

    def _one(m: Dict[str, Any]) -> Dict[str, Any]:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(m['symbol'])}?interval=1d&range=2d"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(req, timeout=7) as r:
                raw = json.loads(r.read().decode("utf-8"))
            mt = raw["chart"]["result"][0]["meta"]
            price = float(mt.get("regularMarketPrice") or 0.0)
            prev = float(mt.get("chartPreviousClose") or mt.get("previousClose") or 0.0)
            chg_pct = ((price - prev) / prev * 100.0) if (price and prev) else 0.0
            return {
                **m,
                "ltp": round(price, 2),
                "change_pct": round(chg_pct, 2),
                "high": round(float(mt.get("regularMarketDayHigh") or price), 2),
                "low": round(float(mt.get("regularMarketDayLow") or price), 2),
                "ok": price > 0,
            }
        except Exception:
            return {**m, "ltp": 0.0, "change_pct": 0.0, "high": 0.0, "low": 0.0, "ok": False}

    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as ex:
        stocks = [r for r in ex.map(_one, items_meta) if r["ok"]]
    stocks.sort(key=lambda x: -x["weight"])

    payload = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S IST"),
        "source": "Yahoo Live",
        "counts": {"total": len(stocks), "dow": sum(1 for s in stocks if s["is_dow"])},
        "stocks": stocks,
    }
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    US_HM_CACHE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    _US_HM_CACHE["ts"] = now
    _US_HM_CACHE["data"] = payload
    return payload
