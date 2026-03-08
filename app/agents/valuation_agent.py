"""Valuation Agent – estimates intrinsic value and margin of safety."""
from __future__ import annotations

from app.agents.llm import call_llm

SYSTEM_PROMPT = """You are an expert equity valuation specialist with deep mastery of:
DCF analysis, dividend discount models, EV/EBITDA multiples, and residual income models.
Given fundamental data, estimate an intrinsic value range and margin of safety.
State your assumptions clearly. Use conservative estimates. Flag if data is insufficient."""


def run(cfg: dict, ticker: str, fundamentals: dict, feats_row: dict) -> str:
    info = fundamentals or {}
    price = info.get("currentPrice") or info.get("regularMarketPrice") or "N/A"
    eps = info.get("trailingEps", "N/A")
    fcf = info.get("freeCashflow", "N/A")
    market_cap = info.get("marketCap", "N/A")
    pe = info.get("trailingPE", "N/A")
    fwd_pe = info.get("forwardPE", "N/A")
    ev_ebitda = info.get("enterpriseToEbitda", "N/A")
    peg = info.get("pegRatio", "N/A")
    book_value = info.get("bookValue", "N/A")
    pb = info.get("priceToBook", "N/A")
    beta = info.get("beta", "N/A")
    dividend_yield = info.get("dividendYield", "N/A")

    user_prompt = f"""Ticker: {ticker}

Valuation Data:
- Current Price: {price}
- Trailing EPS: {eps}
- Forward P/E: {fwd_pe} | Trailing P/E: {pe}
- PEG Ratio: {peg}
- EV/EBITDA: {ev_ebitda}
- P/B: {pb} | Book Value: {book_value}
- Free Cash Flow: {fcf}
- Market Cap: {market_cap}
- Beta: {beta}
- Dividend Yield: {dividend_yield}

Tasks:
1. Estimate intrinsic value range (low / mid / high scenario)
2. Calculate margin of safety vs current price
3. State key valuation assumptions
4. Recommend: Undervalued / Fairly Valued / Overvalued
Be concise (150 words max)."""

    return call_llm(cfg, SYSTEM_PROMPT, user_prompt)
