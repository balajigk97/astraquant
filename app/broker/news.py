"""
AstraQuant – News sentiment scoring
Fetches recent news via yfinance and scores sentiment with keyword analysis.
Optional: deeper analysis via Ollama LLM.
"""
from __future__ import annotations

import re
import yfinance as yf

_POS = {
    "beat", "beats", "surpass", "surpasses", "growth", "profit", "profits", "record",
    "strong", "upgrade", "upgrades", "buy", "outperform", "outperforms", "rise", "rises",
    "rally", "rallies", "boost", "boosts", "gain", "gains", "positive", "bullish",
    "expansion", "revenue", "raises", "dividend", "buyback", "approved", "award",
    "partnership", "contract", "milestone", "breakthrough", "innovation",
}

_NEG = {
    "miss", "misses", "loss", "losses", "decline", "declines", "cut", "cuts",
    "downgrade", "downgrades", "sell", "risk", "risks", "warning", "warnings",
    "fall", "falls", "drop", "drops", "weak", "concern", "concerns", "layoff",
    "layoffs", "debt", "investigation", "lawsuit", "fraud", "recall", "bankruptcy",
    "volatility", "bearish", "contraction", "disappoint", "disappoints",
    "probe", "fine", "fined", "suspended", "halt", "halted", "inflation",
}


def _score_text(text: str) -> float:
    words = set(re.sub(r"[^a-z\s]", "", text.lower()).split())
    pos = len(words & _POS)
    neg = len(words & _NEG)
    total = pos + neg
    return 0.0 if total == 0 else (pos - neg) / total


def _extract_title(article: dict) -> str:
    """Handle both old and new yfinance news formats."""
    # New format: article["content"]["title"]
    content = article.get("content", {})
    if isinstance(content, dict):
        title = content.get("title", "")
        if title:
            return title
    # Old format: article["title"]
    return article.get("title", "")


def get_news_sentiment(ticker: str, n_articles: int = 10) -> dict:
    """
    Fetch recent news for ticker and return:
    {score: float [-1,1], sentiment: str, articles: list[str]}
    """
    try:
        t = yf.Ticker(ticker)
        news = t.news or []
        headlines = [_extract_title(a) for a in news[:n_articles] if _extract_title(a)]

        if not headlines:
            return {"score": 0.0, "sentiment": "neutral", "articles": []}

        scores = [_score_text(h) for h in headlines]
        avg = sum(scores) / len(scores)

        sentiment = "positive" if avg >= 0.15 else ("negative" if avg <= -0.15 else "neutral")
        return {
            "score": round(avg, 3),
            "sentiment": sentiment,
            "articles": headlines[:5],
        }
    except Exception as e:
        return {"score": 0.0, "sentiment": "neutral", "articles": [], "error": str(e)}


def llm_sentiment(cfg: dict, ticker: str, headlines: list[str]) -> float:
    """
    Ask Ollama LLM to score sentiment on a -1 to +1 scale.
    Falls back to 0.0 if LLM is disabled or fails.
    """
    if not cfg.get("llm", {}).get("enabled", False):
        return 0.0
    try:
        from app.agents.llm import call_llm
        prompt = (
            f"Rate the overall stock market sentiment for {ticker} based on these recent news headlines.\n"
            f"Headlines:\n" + "\n".join(f"- {h}" for h in headlines) +
            "\n\nRespond with ONLY a single float between -1.0 (very negative) and +1.0 (very positive). "
            "No explanation, just the number."
        )
        raw = call_llm(cfg, prompt).strip()
        # Extract first float-like token
        import re as _re
        m = _re.search(r"-?\d+\.?\d*", raw)
        if m:
            val = float(m.group())
            return max(-1.0, min(1.0, val))
    except Exception:
        pass
    return 0.0
