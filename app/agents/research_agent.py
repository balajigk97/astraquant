"""Research Analyst Agent – generates a company thesis for top picks."""
from __future__ import annotations

from app.agents.llm import call_llm

SYSTEM_PROMPT = """You are a senior Equity Research Analyst with CFA-level expertise.
Given a ticker, its fundamental data, and quantitative signals, produce a concise investment thesis.
Include: business model summary, key competitive advantages (moat), main growth drivers, key risks,
and a brief catalysts section. Be factual, structured, and concise. Do NOT speculate beyond the data given."""


def run(cfg: dict, ticker: str, fundamentals: dict, feats_row: dict) -> str:
    info = fundamentals or {}
    name = info.get("longName") or info.get("shortName") or ticker
    sector = info.get("sector", "Unknown")
    industry = info.get("industry", "Unknown")
    description = (info.get("longBusinessSummary") or "No description available.")[:800]
    pe = info.get("trailingPE", "N/A")
    pb = info.get("priceToBook", "N/A")
    roe = info.get("returnOnEquity", "N/A")
    rev_growth = info.get("revenueGrowth", "N/A")
    gross_margin = info.get("grossMargins", "N/A")
    debt_eq = info.get("debtToEquity", "N/A")

    user_prompt = f"""Ticker: {ticker}
Company: {name}
Sector: {sector} | Industry: {industry}
Description: {description}

Key Metrics:
- P/E: {pe}
- P/B: {pb}
- ROE: {roe}
- Revenue Growth: {rev_growth}
- Gross Margin: {gross_margin}
- Debt/Equity: {debt_eq}
- Momentum (12-1): {feats_row.get('Momentum', 'N/A')}
- Annual Volatility: {feats_row.get('VolAnn', 'N/A')}
- Alpha Score: {feats_row.get('AlphaScore', 'N/A')}
- Conviction Score: {feats_row.get('ConvictionScore', 'N/A')}/10

Produce a 200-word institutional investment thesis."""

    return call_llm(cfg, SYSTEM_PROMPT, user_prompt)
