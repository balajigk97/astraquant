from __future__ import annotations

import pandas as pd
import requests
from io import StringIO

WIKI_SP500_URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
_HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"}


def _normalize_ticker(t: str) -> str:
    return t.replace(".", "-").strip().upper()


def _is_warrant_or_unit(ticker: str) -> bool:
    """Filter 5-letter NASDAQ SPAC warrants (W), units (U), and rights (R)."""
    return len(ticker) == 5 and ticker.isalpha() and ticker[-1] in ("W", "U", "R")


def _load_sp500_from_wikipedia() -> pd.DataFrame:
    r = requests.get(WIKI_SP500_URL, headers=_HEADERS, timeout=30)
    r.raise_for_status()
    tables = pd.read_html(StringIO(r.text))
    df = tables[0].copy()
    df.columns = [c.strip() for c in df.columns]
    df["Symbol"] = df["Symbol"].astype(str).map(_normalize_ticker)
    return df[["Symbol", "GICS Sector"]].rename(columns={"Symbol": "Ticker", "GICS Sector": "Sector"})


def _load_sp500_from_csv(path: str) -> pd.DataFrame:
    df = pd.read_csv(path)
    cols = {c.lower(): c for c in df.columns}
    if "ticker" not in cols:
        raise ValueError("local_csv_path must contain a 'Ticker' column.")
    df = df.rename(columns={cols["ticker"]: "Ticker"})
    if "sector" in cols:
        df = df.rename(columns={cols["sector"]: "Sector"})
    else:
        df["Sector"] = None
    df["Ticker"] = df["Ticker"].astype(str).map(_normalize_ticker)
    return df[["Ticker", "Sector"]]


def _load_watchlist(path: str) -> pd.DataFrame:
    df = pd.read_csv(path)
    cols = {c.lower(): c for c in df.columns}
    if "ticker" in cols:
        tcol = cols["ticker"]
    elif "symbol" in cols:
        tcol = cols["symbol"]
    else:
        raise ValueError("watchlist_csv_path must contain a 'Ticker' or 'Symbol' column.")
    out = pd.DataFrame({"Ticker": df[tcol].astype(str).map(_normalize_ticker)})
    out["Sector"] = None
    return out


def build_universe(cfg: dict) -> dict:
    src = cfg["universe"]["source"]
    if src == "wikipedia":
        sp = _load_sp500_from_wikipedia()
    elif src == "local_csv":
        sp = _load_sp500_from_csv(cfg["universe"]["local_csv_path"])
    else:
        raise ValueError("universe.source must be 'wikipedia' or 'local_csv'.")

    frames = [sp]

    if cfg["universe"].get("include_watchlist", False):
        wl_path = cfg["universe"]["watchlist_csv_path"]
        try:
            wl = _load_watchlist(wl_path)
            frames.append(wl)
            print(f"  Watchlist loaded: {len(wl)} tickers")
        except FileNotFoundError:
            print(f"  No watchlist found at {wl_path} (optional – skipping)")

    uni = pd.concat(frames, ignore_index=True).drop_duplicates(subset=["Ticker"])
    uni = uni[uni["Ticker"].notna() & (uni["Ticker"].str.len() > 0)]

    if cfg["universe"].get("exclude_warrants_units", True):
        before = len(uni)
        uni = uni[~uni["Ticker"].map(_is_warrant_or_unit)]
        dropped = before - len(uni)
        if dropped:
            print(f"  Filtered {dropped} warrant/unit/right tickers")

    max_n = int(cfg["universe"].get("max_tickers", 600))
    uni = uni.head(max_n)

    tickers = uni["Ticker"].tolist()
    sectors: dict[str, str | None] = {
        r["Ticker"]: (r["Sector"] if pd.notna(r.get("Sector")) else None)
        for _, r in uni.iterrows()
    }

    print(f"  Universe built: {len(tickers)} tickers (source={src})")
    return {"source": src, "tickers": tickers, "sectors": sectors}
