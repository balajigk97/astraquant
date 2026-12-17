from __future__ import annotations

import hashlib
import os
import time
import pandas as pd
import yfinance as yf

from app.data.cache import cache_path, load_parquet, save_parquet, load_json, save_json

_PRICE_BATCH   = 100   # tickers per yfinance batch (safe for rate limits)
_BATCH_SLEEP   = 3     # seconds to sleep between price batches
_FUND_PROGRESS = 50    # print progress every N tickers
_DEFAULT_PRICE_TTL_HOURS = 18.0
_DEFAULT_FUND_TTL_DAYS   = 7.0


def _is_cache_fresh(path: str, max_age_seconds: float) -> bool:
    if not os.path.exists(path):
        return False
    if max_age_seconds <= 0:
        return True
    age = time.time() - os.path.getmtime(path)
    return age <= max_age_seconds


def _price_cache_filename(cfg: dict, tickers: list[str]) -> str:
    """Build a deterministic cache key from tickers + date range + interval to prevent cache poisoning."""
    start = str(cfg["data"].get("start_date", ""))
    end = str(cfg["data"].get("end_date") or "")
    interval = str(cfg["data"].get("price_interval", "1d"))
    norm = sorted({t.strip().upper() for t in tickers if t})
    sig_input = f"{start}|{end}|{interval}|{','.join(norm)}"
    digest = hashlib.sha256(sig_input.encode("utf-8")).hexdigest()[:12]
    return f"prices_{len(norm)}_{digest}.parquet"


def backfill_sectors(sectors: dict[str, str | None], fundamentals: dict[str, dict]) -> dict[str, str | None]:
    """Fill missing sector entries using yfinance fundamentals so sector caps still apply for local_csv universes."""
    out = dict(sectors)
    for tk, info in (fundamentals or {}).items():
        if not out.get(tk) and isinstance(info, dict):
            sec = info.get("sector")
            if sec:
                out[tk] = str(sec)
    return out


def _download_prices_batched(cfg: dict, tickers: list[str]) -> pd.DataFrame:
    start = cfg["data"]["start_date"]
    end = cfg["data"].get("end_date")
    interval = cfg["data"]["price_interval"]
    n_batches = (len(tickers) - 1) // _PRICE_BATCH + 1

    frames = []
    for i in range(0, len(tickers), _PRICE_BATCH):
        batch = tickers[i : i + _PRICE_BATCH]
        batch_num = i // _PRICE_BATCH + 1
        print(f"    price batch {batch_num}/{n_batches} ({len(batch)} tickers) ...")
        try:
            df = yf.download(
                tickers=batch,
                start=start,
                end=end,
                interval=interval,
                auto_adjust=True,
                progress=False,
            )
        except Exception as e:
            print(f"    batch {batch_num} failed: {e}")
            df = pd.DataFrame()

        if df is not None and not df.empty:
            # yfinance default: MultiIndex (Field, Ticker); single ticker: flat
            if not isinstance(df.columns, pd.MultiIndex) and len(batch) == 1:
                df.columns = pd.MultiIndex.from_tuples([(c, batch[0]) for c in df.columns])
            frames.append(df)

        if batch_num < n_batches:
            time.sleep(_BATCH_SLEEP)

    if not frames:
        return pd.DataFrame()
    result = pd.concat(frames, axis=1)
    result = result.loc[:, ~result.columns.duplicated()]
    return result


def _download_fundamentals(ticker: str) -> dict:
    try:
        t = yf.Ticker(ticker)
        return t.get_info() or {}
    except Exception:
        return {}


def fetch_prices_and_fundamentals(cfg: dict, tickers: list[str]) -> dict:
    cache_dir = cfg["data"]["cache_dir"]
    refresh = bool(cfg["data"].get("refresh_cache", False))
    price_ttl_sec = float(cfg["data"].get("price_cache_ttl_hours", _DEFAULT_PRICE_TTL_HOURS)) * 3600.0
    fund_ttl_sec  = float(cfg["data"].get("fundamentals_cache_ttl_days", _DEFAULT_FUND_TTL_DAYS)) * 86400.0

    prices_fp = cache_path(cache_dir, _price_cache_filename(cfg, tickers))
    prices = None if (refresh or not _is_cache_fresh(prices_fp, price_ttl_sec)) else load_parquet(prices_fp)
    if prices is None:
        print(f"  Downloading prices for {len(tickers)} tickers in batches of {_PRICE_BATCH} ...")
        prices = _download_prices_batched(cfg, tickers)
        if prices is not None and not prices.empty:
            save_parquet(prices, prices_fp)
            print(f"  Prices cached -> {prices_fp}")
    else:
        print(f"  Prices loaded from cache ({prices_fp})")

    fundamentals: dict[str, dict] = {}
    missing: list[tuple[str, str]] = []
    for tk in tickers:
        fpath = cache_path(cache_dir, f"fund_{tk}.json")
        f = None if (refresh or not _is_cache_fresh(fpath, fund_ttl_sec)) else load_json(fpath)
        if f is None:
            missing.append((tk, fpath))
        else:
            fundamentals[tk] = f

    if missing:
        print(f"  Fetching fundamentals for {len(missing)} tickers ...")
        for idx, (tk, fpath) in enumerate(missing):
            if idx % _FUND_PROGRESS == 0:
                pct = idx / len(missing) * 100
                print(f"    [{idx}/{len(missing)} {pct:.0f}%] ...")
            f = _download_fundamentals(tk)
            if f:
                save_json(f, fpath)
            fundamentals[tk] = f
        print(f"    [{len(missing)}/{len(missing)} 100%] done")

    return {"prices": prices, "fundamentals": fundamentals}
