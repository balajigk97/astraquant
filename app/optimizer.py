from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.optimize import minimize


def _kelly_fraction(win_rate: float, avg_win: float, avg_loss: float, fraction: float = 0.5) -> float:
    """Half-Kelly position sizing heuristic."""
    if avg_loss == 0:
        return 0.0
    q = 1.0 - win_rate
    k = (win_rate * avg_win - q * avg_loss) / avg_loss
    return max(0.0, k * fraction)


def build_portfolio(cfg: dict, feats: pd.DataFrame, sectors: dict) -> dict:
    cash_target = float(cfg["portfolio"]["cash_buffer_target"])
    max_w = float(cfg["portfolio"]["max_position_weight"])
    min_pos = int(cfg["portfolio"]["min_positions"])
    max_pos = int(cfg["portfolio"]["max_positions"])
    sector_cap = float(cfg["portfolio"]["sector_cap"])

    f = feats.copy().replace([np.inf, -np.inf], np.nan)
    f = f.dropna(subset=["AlphaScore", "VolAnn"])

    # Remove extreme-volatility names
    max_single_vol = float(cfg["risk"]["max_single_name_vol_annual"])
    f = f[f["VolAnn"] <= max_single_vol]

    # Candidate selection: top N by AlphaScore
    candidates = f.head(max(max_pos, min_pos * 2)).copy()

    # Sector diversification guard – enforce sector cap greedily
    # Unclassified tickers (no sector data) are always allowed through
    selected: list[str] = []
    sector_used: dict[str, float] = {}
    for tk, row in candidates.iterrows():
        sec = sectors.get(tk) or "Unclassified"
        if sec == "Unclassified":
            selected.append(tk)
        else:
            used = sector_used.get(sec, 0.0)
            if used < sector_cap:
                selected.append(tk)
                sector_used[sec] = used + (1.0 / max_pos)
        if len(selected) >= max_pos:
            break

    if len(selected) < min_pos:
        for tk in candidates.index:
            if tk not in selected:
                selected.append(tk)
            if len(selected) >= min_pos:
                break

    candidates = f.loc[selected].copy()
    tickers = candidates.index.tolist()
    n = len(tickers)

    alpha = candidates["AlphaScore"].to_numpy()
    alpha = (alpha - np.nanmean(alpha)) / (np.nanstd(alpha) + 1e-9)

    vol = np.clip(candidates["VolAnn"].to_numpy(), 1e-6, None)
    utility = alpha / vol
    utility = np.nan_to_num(utility, nan=0.0)

    target_invested = 1.0 - cash_target

    # Ensure the per-position cap is feasible for the number of candidates
    effective_max_w = max(max_w, target_invested / n + 1e-6)

    def _project_feasible(w: np.ndarray) -> np.ndarray:
        """Iteratively project weights onto [0, max_w] box then rescale to target_invested."""
        w = np.clip(w, 0.0, effective_max_w)
        for _ in range(200):
            s = w.sum()
            if s <= 0:
                w = np.ones(n) / n * target_invested
                break
            w = w / s * target_invested
            w = np.clip(w, 0.0, effective_max_w)
            if w.max() <= effective_max_w + 1e-9:
                break
        return w

    # Initial guess: equal weight (always feasible)
    w0 = _project_feasible(np.ones(n) / n)

    bounds = [(0.0, effective_max_w)] * n
    cons = [{"type": "eq", "fun": lambda w: np.sum(w) - target_invested}]

    def obj(w):
        return -(np.dot(w, utility)) + 0.02 * np.sum(w * w)

    try:
        res = minimize(obj, w0, method="SLSQP", bounds=bounds, constraints=cons, options={"maxiter": 500, "ftol": 1e-9})
        w = _project_feasible(res.x) if res.success else w0
        success = bool(res.success)
        msg = res.message
    except Exception as e:
        w = w0
        success = False
        msg = str(e)

    weights = {tk: float(w[i]) for i, tk in enumerate(tickers) if w[i] > 1e-6}
    weights = {k: v for k, v in weights.items() if v >= 0.005}

    # Final renorm while respecting cap
    weights = {k: float(v) for k, v in weights.items()}
    s = sum(weights.values())
    if s > 0:
        factor = target_invested / s
        weights = {k: min(float(v * factor), effective_max_w) for k, v in weights.items()}
        # Re-normalise once more after capping
        s2 = sum(weights.values())
        if s2 > 0 and abs(s2 - target_invested) > 1e-6:
            weights = {k: float(v * target_invested / s2) for k, v in weights.items()}

    # Per-position metadata
    position_meta = {}
    for tk, wt in weights.items():
        row = f.loc[tk]
        position_meta[tk] = {
            "weight": round(wt, 6),
            "alpha_score": round(float(row.get("AlphaScore", 0)), 4),
            "conviction": round(float(row.get("ConvictionScore", 5)), 1),
            "vol_ann": round(float(row.get("VolAnn", 0)), 4),
            "max_dd": round(float(row.get("MaxDD", 0)), 4),
            "pe": round(float(row.get("PE", float("nan"))), 2) if not np.isnan(row.get("PE", float("nan"))) else None,
            "roe": round(float(row.get("ROE", float("nan"))), 4) if not np.isnan(row.get("ROE", float("nan"))) else None,
            "sector": sectors.get(tk),
        }

    return {
        "cash_weight": float(1.0 - sum(weights.values())),
        "weights": dict(sorted(weights.items(), key=lambda kv: kv[1], reverse=True)),
        "position_meta": position_meta,
        "notes": {
            "optimizer_success": success,
            "optimizer_message": msg,
            "candidate_count": n,
            "selected_count": len(weights),
        },
    }
