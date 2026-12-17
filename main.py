#!/usr/bin/env python3
"""
AstraQuant – Institutional Portfolio Intelligence Agent
Run: python main.py [--refresh] [--no-llm] [--tickers AAPL MSFT ...]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone

from app.utils import load_config, ensure_dirs, utc_now_iso
from app.universe import build_universe
from app.data.ingest import fetch_prices_and_fundamentals, backfill_sectors
from app.features import build_feature_table, compute_daily_returns
from app.optimizer import build_portfolio
from app.risk import run_risk_gate
from app.report import write_markdown_report


BANNER = """
╔═══════════════════════════════════════════════════════╗
║  AstraQuant – Institutional Portfolio Intelligence    ║
║  Autonomous Portfolio Manager Agent                   ║
╚═══════════════════════════════════════════════════════╝
"""


def parse_args():
    p = argparse.ArgumentParser(description="AstraQuant Portfolio Agent")
    p.add_argument("--refresh", action="store_true", help="Force re-download all cached data")
    p.add_argument("--no-llm", action="store_true", help="Skip LLM narrative generation")
    p.add_argument("--tickers", nargs="+", help="Analyse specific tickers only (overrides universe)")
    p.add_argument("--top-narratives", type=int, default=5, help="Number of top positions to generate LLM narratives for")
    p.add_argument("--config", default="config.yaml", help="Path to config file")
    return p.parse_args()


def main():
    print(BANNER)
    args = parse_args()

    cfg = load_config(args.config)

    if args.refresh:
        cfg["data"]["refresh_cache"] = True
        print("⚠  Cache refresh forced.\n")

    if args.no_llm:
        cfg["llm"]["enabled"] = False
        print("ℹ  LLM narratives disabled.\n")

    ensure_dirs(
        cfg["outputs"]["reports_dir"],
        cfg["outputs"]["allocations_dir"],
        cfg["outputs"]["logs_dir"],
    )

    run_id = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")

    # ── 1. Universe ────────────────────────────────────────────────────────────
    print("[ 1/6 ] Building universe …")
    if args.tickers:
        tickers = [t.upper() for t in args.tickers]
        sectors = {t: None for t in tickers}
        universe = {"source": "cli", "tickers": tickers, "sectors": sectors}
        print(f"  CLI override: {tickers}")
    else:
        universe = build_universe(cfg)

    tickers = universe["tickers"]
    sectors = universe["sectors"]

    # ── 2. Data ingestion ──────────────────────────────────────────────────────
    print(f"\n[ 2/6 ] Fetching market data ({len(tickers)} tickers) …")
    market = fetch_prices_and_fundamentals(cfg, tickers)
    sectors = backfill_sectors(sectors, market["fundamentals"])
    universe["sectors"] = sectors

    # ── 3. Feature engineering ─────────────────────────────────────────────────
    print("\n[ 3/6 ] Computing signals & features …")
    feats = build_feature_table(cfg, market)
    returns = compute_daily_returns(market["prices"])
    print(f"  Features computed for {len(feats)} tickers")

    # ── 4. Portfolio optimisation ──────────────────────────────────────────────
    print("\n[ 4/6 ] Running portfolio optimiser …")
    proposal = build_portfolio(cfg, feats, sectors, returns=returns)
    print(f"  Selected {proposal['notes']['selected_count']} positions | "
          f"Cash {proposal['cash_weight']:.2%} | "
          f"Optimiser: {'OK' if proposal['notes']['optimizer_success'] else 'fallback'} "
          f"({proposal['notes'].get('cov_mode', 'standard')})")

    # ── 5. Risk gate ───────────────────────────────────────────────────────────
    print("\n[ 5/6 ] Running risk gate …")
    risk = run_risk_gate(cfg, proposal, feats, sectors, returns=returns)
    status = "✅ PASSED" if risk["pass"] else "❌ FAILED"
    print(f"  Risk gate: {status}")
    if risk["fail_reasons"]:
        for r in risk["fail_reasons"]:
            print(f"    ✗ {r}")
    if risk["warnings"]:
        for w in risk["warnings"][:3]:
            print(f"    ⚠ {w}")

    # ── 6. LLM narratives ─────────────────────────────────────────────────────
    print("\n[ 6/6 ] Generating LLM narratives …")
    narratives: dict = {"pm_memo": "", "positions": {}}

    if cfg.get("llm", {}).get("enabled", False):
        from app.agents import research_agent, valuation_agent, risk_agent, pm_agent

        # PM memo (whole portfolio)
        print("  PM Decision Memo …")
        narratives["pm_memo"] = pm_agent.run(cfg, proposal, risk)

        # Per-position narratives for top N holdings
        top_n = args.top_narratives
        top_tickers = list(proposal["weights"].keys())[:top_n]
        for tk in top_tickers:
            print(f"  Analysing {tk} …")
            fundamentals = market["fundamentals"].get(tk, {})
            feats_row = feats.loc[tk].to_dict() if tk in feats.index else {}
            weight = proposal["weights"].get(tk, 0.0)
            narratives["positions"][tk] = {
                "thesis": research_agent.run(cfg, tk, fundamentals, feats_row),
                "valuation": valuation_agent.run(cfg, tk, fundamentals, feats_row),
                "risk": risk_agent.run(cfg, tk, fundamentals, feats_row, weight),
            }
    else:
        print("  LLM disabled – skipping narratives.")

    # ── Outputs ────────────────────────────────────────────────────────────────
    alloc_out = {
        "run_id": run_id,
        "created_utc": utc_now_iso(),
        "universe_count": len(tickers),
        "selected_count": len(proposal["weights"]),
        "cash_weight": proposal["cash_weight"],
        "weights": proposal["weights"],
        "position_meta": proposal["position_meta"],
        "notes": proposal["notes"],
        "risk_gate": {k: v for k, v in risk.items() if k != "downside_scores"},
    }

    alloc_path = os.path.join(cfg["outputs"]["allocations_dir"], f"alloc_{run_id}.json")
    with open(alloc_path, "w", encoding="utf-8") as f:
        json.dump(alloc_out, f, indent=2)

    report_path = os.path.join(cfg["outputs"]["reports_dir"], f"report_{run_id}.md")
    write_markdown_report(cfg, report_path, universe, market, feats, proposal, risk, alloc_path, narratives)

    log_path = os.path.join(cfg["outputs"]["logs_dir"], f"run_{run_id}.json")
    with open(log_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "run_id": run_id,
                "created_utc": utc_now_iso(),
                "alloc_path": alloc_path,
                "report_path": report_path,
                "risk_pass": risk["pass"],
                "positions": len(proposal["weights"]),
                "cash_weight": proposal["cash_weight"],
                "fail_reasons": risk["fail_reasons"],
            },
            f,
            indent=2,
        )

    print(f"""
{'='*55}
✅  AstraQuant run complete [{run_id}]
   Allocations : {alloc_path}
   Report      : {report_path}
   Log         : {log_path}
{'='*55}""")

    if not risk["pass"]:
        print("\n⛔  Risk Gate FAILED – review report before executing any trades.\n")
        sys.exit(1)


if __name__ == "__main__":
    main()
