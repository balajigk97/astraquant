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


def _shrunk_covariance(returns: pd.DataFrame, tickers: list[str], shrinkage: float = 0.20) -> np.ndarray | None:
    """Compute annualized Ledoit-Wolf-style shrunk covariance matrix (pure numpy)."""
    cols = [t for t in tickers if t in returns.columns]
    if len(cols) != len(tickers) or len(tickers) == 0:
        return None
    sub = returns[tickers].tail(252).dropna(how="all")
    if len(sub) < 20:
        return None
    sub = sub.fillna(0.0).clip(-0.5, 0.5)
    cov = np.cov(sub.to_numpy(dtype=float), rowvar=False)
    if cov.ndim == 0:
        cov = np.array([[float(cov)]], dtype=float)
    cov = np.nan_to_num(cov, nan=0.0, posinf=0.0, neginf=0.0) * 252.0
    diag = np.diag(np.diag(cov))
    shrunk = (1.0 - shrinkage) * cov + shrinkage * diag + np.eye(len(tickers)) * 1e-6
    return np.ascontiguousarray(shrunk, dtype=float)


def build_portfolio(
    cfg: dict,
    feats: pd.DataFrame,
    sectors: dict,
    returns: pd.DataFrame | None = None,
) -> dict:
    cash_target = float(cfg["portfolio"]["cash_buffer_target"])
    max_w = float(cfg["portfolio"]["max_position_weight"])
    min_pos = int(cfg["portfolio"]["min_positions"])
    max_pos = int(cfg["portfolio"]["max_positions"])
    sector_cap = float(cfg["portfolio"]["sector_cap"])
    allow_unclassified = bool(cfg.get("risk", {}).get("allow_unclassified_sector", True))
    corr_thresh = float(cfg.get("risk", {}).get("correlation_cluster_threshold", 0.80))

    f = feats.copy().replace([np.inf, -np.inf], np.nan)
    f = f.dropna(subset=["AlphaScore", "VolAnn"])

    # Remove extreme-volatility and extreme-drawdown names (aligns with risk gate)
    max_single_vol = float(cfg["risk"]["max_single_name_vol_annual"])
    f = f[f["VolAnn"] <= max_single_vol]
    if "MaxDD" in f.columns:
        max_single_dd = float(cfg["risk"]["max_single_name_drawdown"])
        f = f[f["MaxDD"].isna() | (f["MaxDD"] >= -max_single_dd)]

    if f.empty:
        return {
            "cash_weight": 1.0,
            "weights": {},
            "position_meta": {},
            "notes": {
                "optimizer_success": False,
                "optimizer_message": "No eligible candidates after risk filters",
                "candidate_count": 0,
                "selected_count": 0,
            },
        }

    # Candidate pool: top N by AlphaScore (wider pool to allow sector + correlation pruning)
    candidates = f.head(max(max_pos * 2, min_pos * 3)).copy()

    # Precompute pairwise correlation matrix if daily returns are available
    corr_df = None
    if returns is not None and not returns.empty:
        avail = [tk for tk in candidates.index if tk in returns.columns]
        if len(avail) >= 2:
            sub_r = returns[avail].tail(252)
            if len(sub_r) >= 20:
                corr_df = sub_r.corr()

    # Greedy candidate selection enforcing sector diversity AND correlation cluster deduplication
    selected: list[str] = []
    sector_counts: dict[str, int] = {}
    max_names_per_sector = max(1, int(np.ceil(sector_cap / max(max_w, 1e-6))) + 1)
    corr_skipped = 0

    for tk, _row in candidates.iterrows():
        sec = sectors.get(tk) or "Unclassified"

        # Skip if highly correlated with an already-selected higher-alpha pick (e.g. GOOG/GOOGL)
        if corr_df is not None and tk in corr_df.index and selected:
            existing = [s for s in selected if s in corr_df.columns]
            if existing:
                max_c = float(corr_df.loc[tk, existing].abs().max())
                if np.isfinite(max_c) and max_c > corr_thresh:
                    corr_skipped += 1
                    continue

        if sec == "Unclassified" and allow_unclassified:
            selected.append(tk)
        else:
            if sector_counts.get(sec, 0) < max_names_per_sector:
                selected.append(tk)
                sector_counts[sec] = sector_counts.get(sec, 0) + 1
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

    # Never exceed max_position_weight: if n * max_w < target_invested, hold extra cash instead
    effective_max_w = max_w
    effective_target = min(target_invested, n * effective_max_w)

    def _project_feasible(w: np.ndarray) -> np.ndarray:
        """Iteratively project weights onto [0, max_w] box then rescale to effective_target."""
        w = np.clip(w, 0.0, effective_max_w)
        for _ in range(200):
            s = w.sum()
            if s <= 0:
                w = np.ones(n) / n * effective_target
                break
            w = w / s * effective_target
            w = np.clip(w, 0.0, effective_max_w)
            if w.max() <= effective_max_w + 1e-9:
                break
        return w

    # Initial guess: equal weight (always feasible)
    w0 = _project_feasible(np.ones(n) / n)

    bounds = [(0.0, effective_max_w)] * n
    cons: list[dict] = [{"type": "eq", "fun": lambda w: np.sum(w) - effective_target}]

    # Add explicit SLSQP sector cap constraints when feasible
    sector_groups: dict[str, list[int]] = {}
    for idx, tk in enumerate(tickers):
        sec = sectors.get(tk) or "Unclassified"
        if sec == "Unclassified" and allow_unclassified:
            continue
        sector_groups.setdefault(sec, []).append(idx)

    # Cap effective_target by total feasible sector capacity so SLSQP always has a feasible solution
    unclassified_count = sum(
        1 for tk in tickers if (sectors.get(tk) or "Unclassified") == "Unclassified" and allow_unclassified
    )
    max_total_capacity = unclassified_count * effective_max_w + sum(
        min(sector_cap, len(idxs) * effective_max_w) for idxs in sector_groups.values()
    )
    sector_constraints_active = bool(sector_groups) and (max_total_capacity > 1e-6)
    if sector_constraints_active:
        effective_target = min(effective_target, max_total_capacity)
        w0 = _project_feasible(np.ones(n) / n)
        cons = [{"type": "eq", "fun": lambda w: np.sum(w) - effective_target}]
        for _sec, idxs in sector_groups.items():
            idx_arr = np.array(idxs, dtype=int)
            cons.append({"type": "ineq", "fun": lambda w, i=idx_arr: sector_cap - np.sum(w[i])})

    cov = _shrunk_covariance(returns, tickers) if returns is not None else None
    if cov is not None:
        cov_mode = "shrunk_covariance"
        def obj(w):
            w_arr = np.asarray(w, dtype=float)
            port_var = float(np.einsum("i,ij,j->", w_arr, cov, w_arr))
            return -float(np.dot(w_arr, alpha)) + 2.0 * port_var + 0.02 * float(np.dot(w_arr, w_arr))
    else:
        cov_mode = "diagonal_vol_proxy"
        def obj(w):
            w_arr = np.asarray(w, dtype=float)
            return -float(np.dot(w_arr, utility)) + 0.02 * float(np.dot(w_arr, w_arr))

    try:
        res = minimize(obj, w0, method="SLSQP", bounds=bounds, constraints=cons, options={"maxiter": 500, "ftol": 1e-9})
        w = res.x if res.success else w0
        w = np.clip(w, 0.0, effective_max_w)
        if not sector_constraints_active:
            w = _project_feasible(w)
        success = bool(res.success)
        msg = res.message
    except Exception as e:
        w = w0
        success = False
        msg = str(e)

    weights = {tk: float(w[i]) for i, tk in enumerate(tickers) if w[i] > 1e-6}
    weights = {k: v for k, v in weights.items() if v >= 0.005}

    # Final renorm while strictly respecting per-position cap (hold extra cash if len * max_w < target)
    if weights:
        sel_keys = list(weights.keys())
        sel_cap = effective_max_w
        sel_target = min(effective_target, len(sel_keys) * sel_cap)
        sel_vals = np.minimum(
            np.array([float(weights[k]) for k in sel_keys], dtype=float),
            sel_cap,
        )
        for _ in range(200):
            s = sel_vals.sum()
            if s <= 0:
                sel_vals = np.ones(len(sel_keys)) / len(sel_keys) * sel_target
                break
            if abs(s - sel_target) <= 1e-9 and sel_vals.max() <= sel_cap + 1e-9:
                break
            capped = sel_vals >= sel_cap - 1e-9
            if np.all(capped):
                sel_vals = np.minimum(sel_vals, sel_cap)
                break
            rem_target = sel_target - sel_vals[capped].sum()
            uncapped_sum = sel_vals[~capped].sum()
            if rem_target <= 0 or uncapped_sum <= 0:
                sel_vals = np.clip(sel_vals / s * sel_target, 0.0, sel_cap)
            else:
                sel_vals[~capped] = sel_vals[~capped] * (rem_target / uncapped_sum)
                sel_vals = np.clip(sel_vals, 0.0, sel_cap)
        weights = {k: float(v) for k, v in zip(sel_keys, sel_vals)}

    # Enforce sector caps post-renorm if rounding/dust-trim pushed a sector slightly over
    if sector_constraints_active and weights:
        sec_totals: dict[str, float] = {}
        for tk, wt in weights.items():
            sec = sectors.get(tk) or "Unclassified"
            if sec == "Unclassified" and allow_unclassified:
                continue
            sec_totals[sec] = sec_totals.get(sec, 0.0) + wt
        for sec, tot in sec_totals.items():
            if tot > sector_cap + 1e-6:
                scale = sector_cap / tot
                for tk in list(weights.keys()):
                    if (sectors.get(tk) or "Unclassified") == sec:
                        weights[tk] *= scale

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

    # Sort by weight descending, breaking ties (e.g. multiple 5% capped stocks) by AlphaScore descending
    sorted_weights = dict(
        sorted(
            weights.items(),
            key=lambda kv: (round(kv[1], 6), position_meta.get(kv[0], {}).get("alpha_score", 0.0)),
            reverse=True,
        )
    )

    return {
        "cash_weight": float(max(0.0, 1.0 - sum(sorted_weights.values()))),
        "weights": sorted_weights,
        "position_meta": position_meta,
        "notes": {
            "optimizer_success": success,
            "optimizer_message": msg,
            "cov_mode": cov_mode,
            "sector_constraints_active": sector_constraints_active,
            "corr_cluster_skipped": corr_skipped,
            "candidate_count": n,
            "selected_count": len(weights),
        },
    }
