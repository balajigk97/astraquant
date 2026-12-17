"""
AstraQuant – Real-time news monitor
Runs every 15 minutes during market hours, checks news for:
  - All currently held positions
  - Top 10 AstraQuant picks (from latest allocation)
Fires a Telegram alert when significant news is detected on any stock.
Tracks seen headlines to avoid duplicate alerts.
"""
from __future__ import annotations

import os, json, glob, hashlib, html, re, requests
from collections import deque
from pathlib import Path
from datetime import datetime

import yfinance as yf

from app.market_hours import EASTERN, is_news_monitor_active

# ── Sentiment thresholds ──────────────────────────────────────────────────────
ALERT_POSITIVE = 0.25   # score above this → bullish alert
ALERT_NEGATIVE = -0.20  # score below this → bearish alert

# ── Keyword sets ─────────────────────────────────────────────────────────────
_POS = {
    "beat", "beats", "surpass", "surpasses", "growth", "profit", "profits", "record",
    "strong", "upgrade", "upgrades", "buy", "outperform", "rally", "rallies",
    "boost", "gain", "gains", "bullish", "expansion", "revenue", "raises",
    "dividend", "buyback", "approved", "award", "partnership", "contract",
    "milestone", "breakthrough", "innovation", "soar", "soars", "jump", "jumps",
    "surge", "surges", "high", "highs", "recordbreaking",
}
_NEG = {
    "miss", "misses", "loss", "losses", "decline", "declines", "cut", "cuts",
    "downgrade", "downgrades", "sell", "warning", "warnings", "fall", "falls",
    "drop", "drops", "weak", "concern", "concerns", "layoff", "layoffs",
    "debt", "investigation", "lawsuit", "fraud", "recall", "bankruptcy",
    "bearish", "contraction", "disappoint", "probe", "fine", "fined",
    "suspended", "halt", "halted", "crash", "crashes", "plunge", "plunges",
    "tariff", "tariffs", "sanction", "sanctions", "subpoena", "default",
    "downside", "shortfall", "restatement",
}

# ── Seen headlines cache (bounded in-memory FIFO) ────────────────────────────
_MAX_SEEN = 5000
_seen: set[str] = set()
_seen_order: deque[str] = deque()


def _mark_seen(hid: str) -> None:
    if hid in _seen:
        return
    if len(_seen_order) >= _MAX_SEEN:
        oldest = _seen_order.popleft()
        _seen.discard(oldest)
    _seen.add(hid)
    _seen_order.append(hid)


def _headline_id(ticker: str, headline: str) -> str:
    return hashlib.md5(f"{ticker}:{headline}".encode()).hexdigest()


def _score(text: str) -> float:
    words = set(re.sub(r"[^a-z\s]", "", text.lower()).split())
    pos = len(words & _POS)
    neg = len(words & _NEG)
    total = pos + neg
    return 0.0 if total == 0 else (pos - neg) / total


def _send(text: str):
    """Send via main trade-alerts bot."""
    token   = os.getenv("TELEGRAM_BOT_TOKEN", "")
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "")
    if not token or not chat_id:
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"},
            timeout=10,
        )
    except Exception:
        pass


def _get_positions() -> list[str]:
    """Return symbols of current Robinhood positions."""
    try:
        from app.broker import robinhood as rh
        positions = rh.get_positions()
        return [p["symbol"] for p in positions]
    except Exception:
        return []


def _get_top_picks(n: int = 10) -> list[str]:
    """Return top N symbols from latest AstraQuant allocation."""
    try:
        pattern = str(Path(__file__).parents[2] / "outputs" / "allocations" / "alloc_*.json")
        files = sorted(glob.glob(pattern))
        if not files:
            return []
        with open(files[-1]) as f:
            alloc = json.load(f)
        weights = alloc.get("weights", {})
        meta    = alloc.get("position_meta", {})
        def sort_key(item):
            sym, w = item
            return meta.get(sym, {}).get("alpha_score", w * 100)
        return [sym for sym, _ in sorted(weights.items(), key=sort_key, reverse=True)[:n]]
    except Exception:
        return []


def check_news_once(held: list[str] | None = None, picks: list[str] | None = None):
    """
    Scan news for held positions + top picks.
    Sends Telegram alert for any new significant headline.
    """
    if held is None:
        held = _get_positions()
    if picks is None:
        picks = _get_top_picks()

    watchlist = list(dict.fromkeys(held + picks))   # deduplicated, held first

    alerts_sent = 0
    for sym in watchlist:
        try:
            ticker = yf.Ticker(sym)
            news   = ticker.news or []
        except Exception:
            continue

        new_headlines = []
        for article in news[:8]:
            content = article.get("content", {})
            title   = (content.get("title", "") if isinstance(content, dict) else "") or article.get("title", "")
            if not title:
                continue
            hid = _headline_id(sym, title)
            if hid in _seen:
                continue
            _mark_seen(hid)
            new_headlines.append(title)

        if not new_headlines:
            continue

        # Score all new headlines together
        scores = [_score(h) for h in new_headlines]
        avg    = sum(scores) / len(scores)

        if avg >= ALERT_POSITIVE:
            icon = "🟢"
            label = "BULLISH"
        elif avg <= ALERT_NEGATIVE:
            icon = "🔴"
            label = "BEARISH"
        else:
            continue   # neutral — skip

        is_held_str = "📌 <b>HELD</b>" if sym in held else "📋 <b>PICK</b>"
        lines = [
            f"{icon} <b>{html.escape(str(sym))}</b> — {label} news ({is_held_str})  score: {avg:+.2f}\n"
        ]
        for h in new_headlines[:4]:
            lines.append(f"• {html.escape(str(h))}")

        _send("\n".join(lines))
        alerts_sent += 1

    return alerts_sent


def is_market_hours() -> bool:
    if EASTERN is None:
        return True
    now = datetime.now(EASTERN)
    return is_news_monitor_active(now)


def run_news_monitor_loop(interval_minutes: int = 15):
    """
    Blocking loop — call this in a background thread from trader.py.
    Checks news every `interval_minutes` during market hours.
    Survives individual check failures; raises after 10 consecutive errors
    so the parent can restart the thread.
    """
    import time
    print(f"[NEWS] Monitor started — checking every {interval_minutes} min during market hours.")
    consecutive_errors = 0
    while True:
        if is_market_hours():
            try:
                n = check_news_once()
                if n:
                    print(f"[NEWS] {n} alert(s) sent.")
                consecutive_errors = 0
            except Exception as e:
                consecutive_errors += 1
                print(f"[NEWS] Error #{consecutive_errors}: {e}")
                if consecutive_errors >= 10:
                    print("[NEWS] 10 consecutive errors — thread exiting for restart.")
                    _send("⚠️ <b>News monitor</b>: 10 consecutive errors, restarting thread")
                    return
                backoff = min(consecutive_errors * 30, 300)
                time.sleep(backoff)
                continue
        time.sleep(interval_minutes * 60)
