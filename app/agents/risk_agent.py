"""Risk Manager Agent – produces stop-loss, take-profit, and position risk narrative."""
from __future__ import annotations

from app.agents.llm import call_llm

SYSTEM_PROMPT = """You are an institutional Risk Manager with expertise in:
portfolio VaR, position risk, drawdown control, stop-loss policy, and risk-adjusted returns.
Given a position's data, produce a disciplined risk assessment with specific price levels.
Never speculate. Enforce hard rules over intuition."""


def run(cfg: dict, ticker: str, fundamentals: dict, feats_row: dict, weight: float) -> str:
    info = fundamentals or {}
    price = info.get("currentPrice") or info.get("regularMarketPrice") or "N/A"
    beta = info.get("beta", "N/A")
    vol = feats_row.get("VolAnn", "N/A")
    max_dd = feats_row.get("MaxDD", "N/A")
    conviction = feats_row.get("ConvictionScore", "N/A")

    try:
        p = float(price)
        stop_15 = round(p * 0.85, 2)
        stop_10 = round(p * 0.90, 2)
        target_15 = round(p * 1.15, 2)
        target_25 = round(p * 1.25, 2)
    except Exception:
        stop_15 = stop_10 = target_15 = target_25 = "N/A"

    user_prompt = f"""Ticker: {ticker}
Current Price: {price}
Portfolio Weight: {weight:.2%}
Beta: {beta} | Annual Vol: {vol} | Max Drawdown (1yr): {max_dd}
Conviction Score: {conviction}/10

Price Levels (auto-calculated):
- Stop-loss -10%: {stop_10} | -15%: {stop_15}
- Take-profit +15%: {target_15} | +25%: {target_25}

Provide:
1. Recommended stop-loss level with rationale
2. Take-profit / partial exit strategy
3. Key risk factors that would invalidate thesis
4. Sell conditions (quantitative triggers)
Be decisive and institutional (120 words max)."""

    return call_llm(cfg, SYSTEM_PROMPT, user_prompt)
