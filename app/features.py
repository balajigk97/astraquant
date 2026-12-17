from __future__ import annotations

import numpy as np
import pandas as pd


def _get_adj_close_panel(prices: pd.DataFrame, fallback_ticker: str = "SINGLE") -> pd.DataFrame:
    if isinstance(prices.columns, pd.MultiIndex):
        fields = prices.columns.get_level_values(0).unique().tolist()
        field = "Close" if "Close" in fields else fields[0]
        panel = prices[field].copy()
        panel.columns = [str(c).upper() for c in panel.columns]
        return panel
    else:
        field = "Close" if "Close" in prices.columns else prices.columns[0]
        s = prices[[field]].copy()
        s.columns = [fallback_ticker.upper()]
        return s


def compute_daily_returns(prices: pd.DataFrame | None) -> pd.DataFrame:
    """Return a clean daily return panel (dates x uppercase tickers) from raw yfinance prices."""
    if prices is None or prices.empty:
        return pd.DataFrame()
    px = _get_adj_close_panel(prices).copy()
    px.index = pd.to_datetime(px.index)
    px = px.sort_index().dropna(how="all")
    if px.empty:
        return pd.DataFrame()
    return px.pct_change().replace([np.inf, -np.inf], np.nan)


def _to_float(val) -> float:
    """Safely convert a value (including None or non-numeric strings) to float or NaN."""
    if val is None:
        return np.nan
    try:
        f = float(val)
        return f if np.isfinite(f) else np.nan
    except (TypeError, ValueError):
        return np.nan


def _z(x: pd.Series) -> pd.Series:
    x = x.astype(float)
    mu = np.nanmean(x)
    sd = np.nanstd(x)
    if not np.isfinite(sd) or sd == 0:
        return x * 0.0
    return (x - mu) / sd


def build_feature_table(cfg: dict, market: dict) -> pd.DataFrame:
    prices = market["prices"]
    fundamentals = market["fundamentals"]

    if prices is None or prices.empty:
        return pd.DataFrame(columns=[
            "Momentum", "VolAnn", "MaxDD", "ValueScore", "QualityScore",
            "PE", "PB", "ROE", "DebtToEquity", "FreeCashFlow", "RevenueGrowth",
            "GrossMargin", "MarketCap", "MomZ", "ValZ", "QualZ", "VolZ",
            "AlphaScore", "ConvictionScore",
        ])

    px = _get_adj_close_panel(prices).copy()
    px.index = pd.to_datetime(px.index)
    px = px.sort_index().dropna(how="all")

    if px.empty:
        return pd.DataFrame(columns=[
            "Momentum", "VolAnn", "MaxDD", "ValueScore", "QualityScore",
            "PE", "PB", "ROE", "DebtToEquity", "FreeCashFlow", "RevenueGrowth",
            "GrossMargin", "MarketCap", "MomZ", "ValZ", "QualZ", "VolZ",
            "AlphaScore", "ConvictionScore",
        ])

    rets = px.pct_change()

    mom_lb = int(cfg["signals"]["momentum_lookback_days"])
    mom_skip = int(cfg["signals"]["momentum_skip_days"])
    vol_lb = int(cfg["signals"]["volatility_lookback_days"])
    dd_lb = int(cfg["risk"]["max_drawdown_lookback_days"])
    min_hist = int(cfg.get("data", {}).get("min_history_days", 0))

    momentum = px.shift(mom_skip) / px.shift(mom_lb) - 1.0
    vol = rets.rolling(vol_lb).std() * np.sqrt(252)
    rolling_max = px.rolling(252, min_periods=1).max()
    dd = (px / rolling_max) - 1.0
    max_dd = dd.rolling(dd_lb, min_periods=1).min()

    # Enforce min_history_days only when the downloaded panel itself spans >= min_hist trading days
    enforce_min_hist = min_hist > 0 and len(px) >= min_hist

    rows = []
    for tk in px.columns:
        valid_obs = int(px[tk].notna().sum())
        if enforce_min_hist and valid_obs < min_hist:
            continue

        info = fundamentals.get(tk, {}) or {}

        pe = _to_float(info.get("trailingPE"))
        pb = _to_float(info.get("priceToBook"))
        roe = _to_float(info.get("returnOnEquity"))
        debt_to_eq = _to_float(info.get("debtToEquity"))
        fcf = _to_float(info.get("freeCashflow"))
        rev_growth = _to_float(info.get("revenueGrowth"))
        gross_margin = _to_float(info.get("grossMargins"))
        market_cap = _to_float(info.get("marketCap"))

        earnings_yield = (1.0 / pe) if (np.isfinite(pe) and 0 < pe < 200) else np.nan
        book_yield = (1.0 / pb) if (np.isfinite(pb) and 0 < pb < 50) else np.nan
        low_debt = (1.0 / (1.0 + debt_to_eq / 100.0)) if (np.isfinite(debt_to_eq) and debt_to_eq >= 0) else np.nan

        rows.append({
            "Ticker": tk,
            "Momentum": _to_float(momentum[tk].iloc[-1]) if tk in momentum.columns else np.nan,
            "VolAnn": _to_float(vol[tk].iloc[-1]) if tk in vol.columns else np.nan,
            "MaxDD": _to_float(max_dd[tk].iloc[-1]) if tk in max_dd.columns else np.nan,
            "_EarningsYield": earnings_yield,
            "_BookYield": book_yield,
            "_LowDebt": low_debt,
            "PE": pe,
            "PB": pb,
            "ROE": roe,
            "DebtToEquity": debt_to_eq,
            "FreeCashFlow": fcf,
            "RevenueGrowth": rev_growth,
            "GrossMargin": gross_margin,
            "MarketCap": market_cap,
        })

    if not rows:
        return pd.DataFrame(columns=[
            "Momentum", "VolAnn", "MaxDD", "ValueScore", "QualityScore",
            "PE", "PB", "ROE", "DebtToEquity", "FreeCashFlow", "RevenueGrowth",
            "GrossMargin", "MarketCap", "MomZ", "ValZ", "QualZ", "VolZ",
            "AlphaScore", "ConvictionScore",
        ])

    df = pd.DataFrame(rows).set_index("Ticker")
    df = df.replace([np.inf, -np.inf], np.nan)

    # Standardize sub-factors cross-sectionally BEFORE combining so scales (1/PE vs 1/PB, ROE vs D/E) are balanced
    val_components = pd.DataFrame({
        "ey": _z(df["_EarningsYield"]),
        "by": _z(df["_BookYield"]),
    }, index=df.index)
    df["ValueScore"] = val_components.mean(axis=1, skipna=True)

    qual_components = pd.DataFrame({
        "roe": _z(df["ROE"]),
        "ld": _z(df["_LowDebt"]),
        "gm": _z(df["GrossMargin"]),
    }, index=df.index)
    df["QualityScore"] = qual_components.mean(axis=1, skipna=True)
    df = df.drop(columns=["_EarningsYield", "_BookYield", "_LowDebt"])

    df["MomZ"] = _z(df["Momentum"])
    df["ValZ"] = _z(df["ValueScore"])
    df["QualZ"] = _z(df["QualityScore"])
    df["VolZ"] = _z(df["VolAnn"])

    w_m = float(cfg["signals"]["momentum_weight"])
    w_v = float(cfg["signals"]["value_weight"])
    w_q = float(cfg["signals"]["quality_weight"])

    # Require valid Momentum & VolAnn so tickers without price signals aren't rewarded with 0.0 z-score
    has_price_signals = df["MomZ"].notna() & df["VolZ"].notna()
    df["AlphaScore"] = np.where(
        has_price_signals,
        w_m * df["MomZ"].fillna(0)
        + w_v * df["ValZ"].fillna(0)
        + w_q * df["QualZ"].fillna(0)
        - 0.25 * df["VolZ"].fillna(0),
        np.nan,
    )

    # Conviction score (1-10)
    s = df["AlphaScore"]
    mn, mx = s.min(), s.max()
    if pd.notna(mn) and pd.notna(mx) and mx > mn:
        df["ConvictionScore"] = ((s - mn) / (mx - mn) * 9 + 1).round(1)
    else:
        df["ConvictionScore"] = np.where(s.notna(), 5.0, np.nan)

    return df.sort_values("AlphaScore", ascending=False, na_position="last")
