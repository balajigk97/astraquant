"""
AstraQuant – Telegram notifications
Sends real-time trade alerts, daily summaries, and risk warnings to your phone.

Setup:
  1. Open Telegram → search @BotFather → /newbot → copy the token
  2. Start a chat with your new bot, send any message
  3. Visit https://api.telegram.org/bot<TOKEN>/getUpdates → copy your chat_id
  4. Add to .env:
       TELEGRAM_BOT_TOKEN=123456789:ABC-...
       TELEGRAM_CHAT_ID=987654321
"""
from __future__ import annotations

import html
import os
import requests

_BASE = "https://api.telegram.org/bot{token}/sendMessage"


def _token() -> str:
    return os.getenv("TELEGRAM_BOT_TOKEN", "")


def _chat_id() -> str:
    return os.getenv("TELEGRAM_CHAT_ID", "")


def enabled() -> bool:
    return bool(_token() and _chat_id())


def send(text: str, parse_mode: str = "HTML", _retries: int = 3) -> bool:
    """Send a message with retry + backoff. Returns True on success."""
    if not enabled():
        return False
    url = _BASE.format(token=_token())
    payload = {"chat_id": _chat_id(), "text": text, "parse_mode": parse_mode}
    for attempt in range(_retries):
        try:
            r = requests.post(url, json=payload, timeout=8)
            if r.ok:
                return True
            if r.status_code == 429:
                retry_after = int(r.headers.get("Retry-After", 5))
                import time; time.sleep(retry_after)
                continue
            print(f"  [TG] HTTP {r.status_code} on attempt {attempt + 1}")
        except requests.exceptions.Timeout:
            print(f"  [TG] timeout on attempt {attempt + 1}")
        except Exception as e:
            print(f"  [TG] send failed on attempt {attempt + 1}: {e}")
            break
        if attempt < _retries - 1:
            import time; time.sleep(2 ** attempt)
    return False


# ── Formatted alert helpers ────────────────────────────────────────────────────

def alert_buy(symbol: str, dollars: float, weight: float,
              news_score: float, news_sentiment: str, dry_run: bool = False) -> None:
    mode = "📋 PAPER" if dry_run else "✅ LIVE"
    send(
        f"{mode} <b>BUY {html.escape(str(symbol))}</b>\n"
        f"💵 Amount:  <code>${dollars:,.2f}</code>\n"
        f"⚖️  Weight:  <code>{weight:.1%}</code>\n"
        f"📰 News:    <code>{html.escape(str(news_sentiment))} ({news_score:+.2f})</code>"
    )


def alert_sell(symbol: str, pnl_pct: float, quantity: float,
               reason: str, dry_run: bool = False) -> None:
    mode = "📋 PAPER" if dry_run else "✅ LIVE"
    emoji = "🟢" if pnl_pct >= 0 else "🔴"
    send(
        f"{mode} <b>SELL {html.escape(str(symbol))}</b>\n"
        f"{emoji} P&amp;L:    <code>{pnl_pct:+.2%}</code>\n"
        f"📦 Qty:     <code>{quantity:.4f}</code>\n"
        f"📌 Reason:  {html.escape(str(reason))}"
    )


def alert_pdt_block(symbol: str, pnl_pct: float) -> None:
    send(
        f"🛡 <b>PDT BLOCK – {html.escape(str(symbol))}</b>\n"
        f"Would sell at {pnl_pct:+.2%} but was bought today.\n"
        f"Will re-evaluate tomorrow."
    )


def alert_risk_gate_fail(reasons: list[str]) -> None:
    body = "\n".join(f"• {html.escape(str(r))}" for r in reasons)
    send(f"🚨 <b>Risk Gate FAILED – no buys today</b>\n{body}")


def alert_cycle_summary(sells: int, buys: int, cash: float,
                        equity: float, mode: str) -> None:
    send(
        f"📊 <b>AstraQuant Cycle Complete [{html.escape(str(mode))}]</b>\n"
        f"🔴 Sells:  <code>{sells}</code>\n"
        f"🟢 Buys:   <code>{buys}</code>\n"
        f"💵 Cash:   <code>${cash:,.2f}</code>\n"
        f"📈 Equity: <code>${equity:,.2f}</code>"
    )


def alert_market_open(equity: float, cash: float, positions: int) -> None:
    send(
        f"🔔 <b>Market Open – AstraQuant Active</b>\n"
        f"📈 Equity:    <code>${equity:,.2f}</code>\n"
        f"💵 Cash:      <code>${cash:,.2f}</code>\n"
        f"📦 Positions: <code>{positions}</code>"
    )


def alert_daemon_started(mode: str, interval_min: int) -> None:
    send(
        f"🚀 <b>AstraQuant Daemon Started [{html.escape(str(mode))}]</b>\n"
        f"⏱ Checking every <code>{interval_min} min</code> during market hours\n"
        f"📱 You'll receive alerts for every trade."
    )


def alert_error(context: str, error: str) -> None:
    send(f"⚠️ <b>AstraQuant Error</b>\n📍 {html.escape(str(context))}\n❌ {html.escape(str(error))}")
