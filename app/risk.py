from __future__ import annotations

import numpy as np
import pandas as pd


def run_risk_gate(cfg: dict, proposal: dict, feats: pd.DataFrame, sectors: dict) -> dict:
    weights = proposal["weights"]
    cash = proposal["cash_weight"]

    fail_reasons: list[str] = []
    warn_reasons: list[str] = []

    # ── Cash buffer ──────────────────────────────────────────────────────────
    cash_min = float(cfg["portfolio"]["cash_buffer_min"])
    if cash < cash_min:
        fail_reasons.append(f"Cash buffer {cash:.2%} below minimum {cash_min:.2%}")

    # ── Position size cap ────────────────────────────────────────────────────
    max_w = float(cfg["portfolio"]["max_position_weight"])
    for tk, w in weights.items():
        if w > max_w + 1e-6:
            fail_reasons.append(f"{tk} weight {w:.2%} exceeds cap {max_w:.2%}")

    # ── Portfolio volatility proxy (weighted avg individual vol) ─────────────
    max_port_vol = float(cfg["risk"]["max_portfolio_vol_annual"])
    vol_list, wt_list = [], []
    for tk, w in weights.items():
        if tk in feats.index and np.isfinite(feats.loc[tk, "VolAnn"]):
            vol_list.append(float(feats.loc[tk, "VolAnn"]))
            wt_list.append(w)
        else:
            warn_reasons.append(f"No VolAnn for {tk}")

    port_vol_proxy = 0.0
    if wt_list:
        port_vol_proxy = float(np.dot(wt_list, vol_list) / sum(wt_list))
        if port_vol_proxy > max_port_vol:
            fail_reasons.append(f"Port vol proxy {port_vol_proxy:.2f} > limit {max_port_vol:.2f}")

    # ── Single-name drawdown cap ─────────────────────────────────────────────
    max_dd_allowed = float(cfg["risk"]["max_single_name_drawdown"])
    for tk in weights:
        if tk in feats.index and np.isfinite(feats.loc[tk, "MaxDD"]):
            dd = float(feats.loc[tk, "MaxDD"])
            if dd < -max_dd_allowed:
                fail_reasons.append(f"{tk} MaxDD {dd:.2%} exceeds limit -{max_dd_allowed:.2%}")
        else:
            warn_reasons.append(f"No MaxDD for {tk}")

    # ── Sector caps ──────────────────────────────────────────────────────────
    sector_cap = float(cfg["portfolio"]["sector_cap"])
    allow_unclassified = bool(cfg["risk"].get("allow_unclassified_sector", True))
    sector_exposure: dict[str, float] = {}
    for tk, w in weights.items():
        sec = sectors.get(tk) or "Unclassified"
        sector_exposure[sec] = sector_exposure.get(sec, 0.0) + w

    for sec, w in sector_exposure.items():
        if sec == "Unclassified" and allow_unclassified:
            continue
        if w > sector_cap + 1e-6:
            fail_reasons.append(f"Sector '{sec}' {w:.2%} > cap {sector_cap:.2%}")

    # ── Concentration check ──────────────────────────────────────────────────
    if len(weights) < int(cfg["portfolio"]["min_positions"]):
        fail_reasons.append(
            f"Only {len(weights)} positions selected, below min {cfg['portfolio']['min_positions']}"
        )

    # ── Downside probability score (simple heuristic) ────────────────────────
    downside_scores = {}
    for tk, w in weights.items():
        if tk in feats.index:
            row = feats.loc[tk]
            vol = row.get("VolAnn", 0) or 0
            dd = abs(row.get("MaxDD", 0) or 0)
            # 0 = very low downside risk, 10 = very high
            score = round(min(10, (vol * 10 + dd * 10) / 2), 1)
            downside_scores[tk] = score

    passed = len(fail_reasons) == 0
    return {
        "pass": passed,
        "fail_reasons": fail_reasons,
        "warnings": warn_reasons,
        "port_vol_proxy": round(port_vol_proxy, 4),
        "sector_exposure": {
            k: float(v)
            for k, v in sorted(sector_exposure.items(), key=lambda kv: kv[1], reverse=True)
        },
        "downside_scores": downside_scores,
    }
