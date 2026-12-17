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
    return px.pct_change(fill_method=None).replace([np.inf, -np.inf], np.nan)


def _to_float(val) -> float:
    """Safely convert a value (including None or non-numeric strings) to float or NaN."""
    if val is None:
        return np.nan
    try:
        f = float(val)
        return f if np.isfinite(f) else np.nan
    except (TypeError, ValueError):
        return np.nan


def _z(x: pd.Series, clip: float = 3.0) -> pd.Series:
    """Cross-sectional z-score with winsorization clipping to prevent single outliers (e.g. 2600% ROE) from skewing ranks."""
    x = x.astype(float)
    valid = x.dropna()
    if len(valid) < 2:
        return x * 0.0
    # Winsorize at 2nd/98th percentile when cross-section is large enough
    if len(valid) >= 20:
        lo, hi = np.nanpercentile(valid, [2, 98])
        x_w = x.clip(lower=lo, upper=hi)
    else:
        x_w = x
    mu = np.nanmean(x_w)
    sd = np.nanstd(x_w)
    if not np.isfinite(sd) or sd == 0:
        return x * 0.0
    return ((x_w - mu) / sd).clip(lower=-clip, upper=clip)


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

    rets = px.pct_change(fill_method=None)

    mom_lb = int(cfg["signals"]["momentum_lookback_days"])
    mom_skip = int(cfg["signals"]["momentum_skip_days"])
    vol_lb = int(cfg["signals"]["volatility_lookback_days"])
    dd_lb = int(cfg["risk"]["max_drawdown_lookback_days"])
    min_hist = int(cfg.get("data", {}).get("min_history_days", 0))

    # Multi-horizon momentum: 12-1M medium-term + 3M (63d) near-term acceleration + 50d trend confirmation
    mom_12_1 = px.shift(mom_skip) / px.shift(mom_lb) - 1.0
    mom_3m = px / px.shift(63) - 1.0
    sma_50 = px.rolling(50, min_periods=25).mean()
    trend_50 = (px / sma_50) - 1.0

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
        fwd_pe = _to_float(info.get("forwardPE"))
        pb = _to_float(info.get("priceToBook"))
        roe = _to_float(info.get("returnOnEquity"))
        debt_to_eq = _to_float(info.get("debtToEquity"))
        fcf = _to_float(info.get("freeCashflow"))
        rev_growth = _to_float(info.get("revenueGrowth"))
        gross_margin = _to_float(info.get("grossMargins"))
        market_cap = _to_float(info.get("marketCap"))

        # Value sub-factors (prefer forward + trailing earnings yield & FCF yield alongside book yield)
        earnings_yield = (1.0 / pe) if (np.isfinite(pe) and 0 < pe < 200) else np.nan
        fwd_ey = (1.0 / fwd_pe) if (np.isfinite(fwd_pe) and 0 < fwd_pe < 200) else np.nan
        fcf_yield = (fcf / market_cap) if (np.isfinite(fcf) and np.isfinite(market_cap) and market_cap > 0) else np.nan
        book_yield = (1.0 / pb) if (np.isfinite(pb) and 0 < pb < 50) else np.nan
        # Cap extreme ROE artifacts (e.g. near-zero equity from buybacks)
        roe_clean = float(np.clip(roe, -1.0, 1.5)) if np.isfinite(roe) else np.nan
        low_debt = (1.0 / (1.0 + debt_to_eq / 100.0)) if (np.isfinite(debt_to_eq) and debt_to_eq >= 0) else np.nan

        rows.append({
            "Ticker": tk,
            "Momentum": _to_float(mom_12_1[tk].iloc[-1]) if tk in mom_12_1.columns else np.nan,
            "Momentum3M": _to_float(mom_3m[tk].iloc[-1]) if tk in mom_3m.columns else np.nan,
            "Trend50D": _to_float(trend_50[tk].iloc[-1]) if tk in trend_50.columns else np.nan,
            "VolAnn": _to_float(vol[tk].iloc[-1]) if tk in vol.columns else np.nan,
            "MaxDD": _to_float(max_dd[tk].iloc[-1]) if tk in max_dd.columns else np.nan,
            "_EarningsYield": earnings_yield,
            "_FwdEY": fwd_ey,
            "_FcfYield": fcf_yield,
            "_BookYield": book_yield,
            "_RoeClean": roe_clean,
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
            "Momentum", "Momentum3M", "Trend50D", "VolAnn", "MaxDD", "ValueScore", "QualityScore",
            "PE", "PB", "ROE", "DebtToEquity", "FreeCashFlow", "RevenueGrowth",
            "GrossMargin", "MarketCap", "MomZ", "ValZ", "QualZ", "VolZ",
            "AlphaScore", "ConvictionScore",
        ])

    df = pd.DataFrame(rows).set_index("Ticker")
    df = df.replace([np.inf, -np.inf], np.nan)

    # Standardize value sub-factors cross-sectionally (trailing P/E + forward P/E + FCF yield + P/B)
    val_components = pd.DataFrame({
        "ey": _z(df["_EarningsYield"]),
        "fey": _z(df["_FwdEY"]),
        "fcf": _z(df["_FcfYield"]),
        "by": _z(df["_BookYield"]),
    }, index=df.index)
    df["ValueScore"] = val_components.mean(axis=1, skipna=True)

    # Standardize quality sub-factors (winsorized ROE + low debt + gross margin + revenue growth)
    qual_components = pd.DataFrame({
        "roe": _z(df["_RoeClean"]),
        "ld": _z(df["_LowDebt"]),
        "gm": _z(df["GrossMargin"]),
        "rg": _z(df["RevenueGrowth"]),
    }, index=df.index)
    df["QualityScore"] = qual_components.mean(axis=1, skipna=True)
    df = df.drop(columns=["_EarningsYield", "_FwdEY", "_FcfYield", "_BookYield", "_RoeClean", "_LowDebt"])

    # Blend 12-1M momentum (55%), 3M near-term momentum (30%), and 50D trend confirmation (15%)
    mom_12_z = _z(df["Momentum"])
    mom_3m_z = _z(df["Momentum3M"])
    trend_z  = _z(df["Trend50D"])
    df["MomZ"] = (
        0.55 * mom_12_z
        + 0.30 * mom_3m_z.fillna(mom_12_z)
        + 0.15 * trend_z.fillna(0.0)
    )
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
