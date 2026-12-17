from __future__ import annotations

import os
import numpy as np
from datetime import datetime, timezone

from app.utils import fmt_pct, fmt_f


def write_markdown_report(
    cfg: dict,
    path: str,
    universe: dict,
    market: dict,
    feats,
    proposal: dict,
    risk: dict,
    alloc_path: str,
    narratives: dict | None = None,
) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    weights = proposal["weights"]
    cash = proposal["cash_weight"]
    pm_memo = (narratives or {}).get("pm_memo", "")
    position_narratives = (narratives or {}).get("positions", {})

    L: list[str] = []

    L += [
        f"# AstraQuant – Portfolio Report",
        f"**{cfg['project']['name']}**  |  Generated: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        "",
        "> ⚠️ **Disclaimer**: This report is for educational and decision-support purposes only.",
        "> You retain full responsibility for all investment decisions.",
        "",
    ]

    # ── Portfolio Manager Memo ────────────────────────────────────────────────
    if pm_memo:
        L += ["## Portfolio Manager Decision Memo", "", pm_memo, ""]

    # ── Executive Summary ─────────────────────────────────────────────────────
    L += [
        "## Executive Summary",
        "",
        f"| Metric | Value |",
        f"|---|---|",
        f"| Universe | {len(universe['tickers'])} tickers |",
        f"| Selected Positions | {len(weights)} |",
        f"| Cash Buffer | {fmt_pct(cash)} |",
        f"| Risk Gate | {'✅ PASSED' if risk['pass'] else '❌ FAILED'} |",
        f"| Port Vol Proxy (ann.) | {fmt_pct(risk.get('port_vol_proxy', 0))} |",
        f"| Port Vol Actual (cov, ann.) | {fmt_pct(risk['port_vol_actual']) if risk.get('port_vol_actual') is not None else '—'} |",
        f"| Allocations File | `{alloc_path}` |",
        "",
    ]

    # ── Risk Gate ─────────────────────────────────────────────────────────────
    L += ["## Risk Gate"]
    if not risk["pass"]:
        L += ["", "**⛔ RISK GATE FAILED – DO NOT EXECUTE TRADES UNTIL RESOLVED**", ""]
        L += ["### Failures"]
        for r in risk["fail_reasons"]:
            L += [f"- {r}"]
    else:
        L += ["", "All risk checks passed.", ""]

    if risk.get("warnings"):
        L += ["", "### Warnings"]
        for w in risk["warnings"]:
            L += [f"- {w}"]
    L += [""]

    # ── Sector Exposure ───────────────────────────────────────────────────────
    L += ["## Sector Exposure", "", "| Sector | Weight |", "|---|---:|"]
    for sec, w in risk["sector_exposure"].items():
        L += [f"| {sec} | {fmt_pct(w)} |"]
    L += [""]

    # ── Proposed Allocations ──────────────────────────────────────────────────
    L += [
        "## Proposed Allocations",
        "",
        "| # | Ticker | Sector | Weight | Conviction | AlphaScore | Vol (ann) | MaxDD | P/E | ROE |",
        "|---:|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for i, (tk, w) in enumerate(weights.items(), 1):
        meta = proposal["position_meta"].get(tk, {})
        sec = meta.get("sector") or "—"
        conv = meta.get("conviction", "—")
        alpha = meta.get("alpha_score", "—")
        vol = meta.get("vol_ann", "—")
        dd = meta.get("max_dd", "—")
        pe = meta.get("pe")
        pe_str = pe if pe is not None else "—"
        roe = meta.get("roe")
        roe_str = fmt_pct(roe) if roe is not None else "—"
        L += [f"| {i} | **{tk}** | {sec} | {fmt_pct(w)} | {conv}/10 | {fmt_f(alpha, 3)} | {fmt_pct(vol)} | {fmt_pct(dd)} | {pe_str} | {roe_str} |"]
    L += [f"| | **CASH** | — | {fmt_pct(cash)} | — | — | — | — | — | — |", ""]

    # ── Per-Position Narratives ───────────────────────────────────────────────
    if position_narratives:
        L += ["## Position Narratives", ""]
        for tk, narr in position_narratives.items():
            L += [f"### {tk}", ""]
            if narr.get("thesis"):
                L += ["**Research Thesis**", "", narr["thesis"], ""]
            if narr.get("valuation"):
                L += ["**Valuation**", "", narr["valuation"], ""]
            if narr.get("risk"):
                L += ["**Risk Assessment**", "", narr["risk"], ""]

    # ── Top 25 Ranked (watchlist) ─────────────────────────────────────────────
    L += [
        "## Top 25 Ranked Names (Review Queue)",
        "",
        "| Rank | Ticker | AlphaScore | Conviction | Momentum | Vol (ann) | MaxDD |",
        "|---:|---|---:|---:|---:|---:|---:|",
    ]
    for i, (tk, row) in enumerate(feats.head(25).iterrows(), 1):
        L += [
            f"| {i} | {tk} | {fmt_f(row.get('AlphaScore', float('nan')), 3)} | "
            f"{fmt_f(row.get('ConvictionScore', float('nan')), 1)}/10 | "
            f"{fmt_f(row.get('Momentum', float('nan')), 3)} | "
            f"{fmt_pct(row.get('VolAnn', float('nan')))} | "
            f"{fmt_pct(row.get('MaxDD', float('nan')))} |"
        ]
    L += [""]

    # ── Governance ───────────────────────────────────────────────────────────
    L += [
        "## Governance & Audit Notes",
        "",
        "- Every run produces this report + a JSON allocation file + a run log.",
        "- If Risk Gate fails → **NO TRADE** until issues are resolved.",
        "- Rebalance quarterly or when drift > 5% from target weights.",
        "- Sell triggers: thesis break, 2 consecutive earnings misses, debt spike, -15% drawdown.",
        "- This system is paper-trade mode by default. Human approval required before live execution.",
    ]

    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")

    print(f"  Report written → {path}")
