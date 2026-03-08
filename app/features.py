from __future__ import annotations

import numpy as np
import pandas as pd


def _get_adj_close_panel(prices: pd.DataFrame) -> pd.DataFrame:
    if isinstance(prices.columns, pd.MultiIndex):
        fields = prices.columns.get_level_values(0).unique().tolist()
        field = "Close" if "Close" in fields else fields[0]
        panel = prices[field].copy()
        panel.columns = [str(c).upper() for c in panel.columns]
        return panel
    else:
        field = "Close" if "Close" in prices.columns else prices.columns[0]
        s = prices[[field]].copy()
        s.columns = ["SINGLE"]
        return s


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

    px = _get_adj_close_panel(prices).copy()
    px.index = pd.to_datetime(px.index)
    px = px.sort_index().dropna(how="all")

    rets = px.pct_change()

    mom_lb = int(cfg["signals"]["momentum_lookback_days"])
    mom_skip = int(cfg["signals"]["momentum_skip_days"])
    vol_lb = int(cfg["signals"]["volatility_lookback_days"])
    dd_lb = int(cfg["risk"]["max_drawdown_lookback_days"])

    momentum = px.shift(mom_skip) / px.shift(mom_lb) - 1.0
    vol = rets.rolling(vol_lb).std() * np.sqrt(252)
    rolling_max = px.rolling(252, min_periods=1).max()
    dd = (px / rolling_max) - 1.0
    max_dd = dd.rolling(dd_lb, min_periods=1).min()

    rows = []
    for tk in px.columns:
        info = fundamentals.get(tk, {}) or {}

        pe = info.get("trailingPE", np.nan)
        pb = info.get("priceToBook", np.nan)
        roe = info.get("returnOnEquity", np.nan)
        debt_to_eq = info.get("debtToEquity", np.nan)
        fcf = info.get("freeCashflow", np.nan)
        rev_growth = info.get("revenueGrowth", np.nan)
        gross_margin = info.get("grossMargins", np.nan)
        market_cap = info.get("marketCap", np.nan)

        # Value score
        val_parts = []
        if np.isfinite(pe) and 0 < pe < 200:
            val_parts.append(1.0 / pe)
        if np.isfinite(pb) and 0 < pb < 50:
            val_parts.append(1.0 / pb)
        value_score = float(np.mean(val_parts)) if val_parts else np.nan

        # Quality score
        qual_parts = []
        if np.isfinite(roe):
            qual_parts.append(float(roe))
        if np.isfinite(debt_to_eq) and debt_to_eq >= 0:
            qual_parts.append(1.0 / (1.0 + float(debt_to_eq)))
        if np.isfinite(gross_margin):
            qual_parts.append(float(gross_margin))
        quality_score = float(np.mean(qual_parts)) if qual_parts else np.nan

        rows.append({
            "Ticker": tk,
            "Momentum": float(momentum[tk].iloc[-1]) if tk in momentum.columns else np.nan,
            "VolAnn": float(vol[tk].iloc[-1]) if tk in vol.columns else np.nan,
            "MaxDD": float(max_dd[tk].iloc[-1]) if tk in max_dd.columns else np.nan,
            "ValueScore": value_score,
            "QualityScore": quality_score,
            "PE": float(pe) if np.isfinite(pe) else np.nan,
            "PB": float(pb) if np.isfinite(pb) else np.nan,
            "ROE": float(roe) if np.isfinite(roe) else np.nan,
            "DebtToEquity": float(debt_to_eq) if np.isfinite(debt_to_eq) else np.nan,
            "FreeCashFlow": float(fcf) if np.isfinite(fcf) else np.nan,
            "RevenueGrowth": float(rev_growth) if np.isfinite(rev_growth) else np.nan,
            "GrossMargin": float(gross_margin) if np.isfinite(gross_margin) else np.nan,
            "MarketCap": float(market_cap) if np.isfinite(market_cap) else np.nan,
        })

    df = pd.DataFrame(rows).set_index("Ticker")
    df = df.replace([np.inf, -np.inf], np.nan)

    df["MomZ"] = _z(df["Momentum"])
    df["ValZ"] = _z(df["ValueScore"])
    df["QualZ"] = _z(df["QualityScore"])
    df["VolZ"] = _z(df["VolAnn"])

    w_m = float(cfg["signals"]["momentum_weight"])
    w_v = float(cfg["signals"]["value_weight"])
    w_q = float(cfg["signals"]["quality_weight"])

    df["AlphaScore"] = (
        w_m * df["MomZ"].fillna(0)
        + w_v * df["ValZ"].fillna(0)
        + w_q * df["QualZ"].fillna(0)
        - 0.25 * df["VolZ"].fillna(0)
    )

    # Conviction score (1-10)
    s = df["AlphaScore"]
    mn, mx = s.min(), s.max()
    if mx > mn:
        df["ConvictionScore"] = ((s - mn) / (mx - mn) * 9 + 1).round(1)
    else:
        df["ConvictionScore"] = 5.0

    return df.sort_values("AlphaScore", ascending=False)
