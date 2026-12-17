"""
Daily morning briefing — top 10 AstraQuant picks sent via Telegram.
Called automatically by trader.py at 9:00 AM ET every market day.
Uses TELEGRAM_BRIEF_TOKEN + TELEGRAM_BRIEF_CHAT_ID if set, otherwise falls back
to the main TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID.
"""
from __future__ import annotations

import glob
import html
import json
import os
from pathlib import Path
import requests


def _brief_send(text: str) -> bool:
    """Send via the dedicated brief bot, falling back to the main bot."""
    token   = os.getenv("TELEGRAM_BRIEF_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN", "")
    chat_id = os.getenv("TELEGRAM_BRIEF_CHAT_ID") or os.getenv("TELEGRAM_CHAT_ID", "")
    if not token or not chat_id:
        return False
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"},
            timeout=10,
        )
        if not r.ok:
            print(f"  [BRIEF] Telegram HTTP {r.status_code}: {r.text[:200]}")
        return r.ok
    except Exception as e:
        print(f"  [BRIEF] Telegram send failed: {e}")
        return False


def _latest_alloc():
    pattern = str(Path(__file__).parents[2] / "outputs" / "allocations" / "alloc_*.json")
    files = sorted(glob.glob(pattern))
    if not files:
        return None
    with open(files[-1]) as f:
        return json.load(f)


def send_daily_brief():
    alloc = _latest_alloc()
    if not alloc:
        _brief_send("⚠️ <b>AstraQuant Daily Brief</b>\nNo allocation data found. Run <code>python main.py --no-llm</code> to generate picks.")
        return

    weights = alloc.get("weights", {})
    meta    = alloc.get("position_meta", {})
    created = alloc.get("created_utc", "")[:10]

    def sort_key(item):
        sym, w = item
        m = meta.get(sym, {})
        return m.get("alpha_score", w * 100)

    top10 = sorted(weights.items(), key=sort_key, reverse=True)[:10]

    lines = [f"📊 <b>AstraQuant Top 10 Picks — {created}</b>\n"]
    for i, (sym, w) in enumerate(top10, 1):
        m       = meta.get(sym, {})
        score   = m.get("alpha_score")
        conv    = m.get("conviction")
        vol     = m.get("vol_ann")
        max_dd  = m.get("max_dd")
        sector  = m.get("sector") or "—"

        score_str  = f"{score:.2f}" if score is not None else "—"
        conv_str   = f"{conv:.1f}/10" if conv is not None else "—"
        vol_str    = f"{vol:.0%}" if vol is not None else "—"
        dd_str     = f"{max_dd:.0%}" if max_dd is not None else "—"

        # Conviction label (1-10 scale)
        if conv is not None:
            label = "🟢 Strong" if conv >= 7 else ("🟡 Moderate" if conv >= 4 else "🔴 Weak")
        else:
            label = ""

        safe_sym = html.escape(str(sym))
        safe_sector = html.escape(str(sector))
        lines.append(
            f"{i}. <b>{safe_sym}</b> — {w:.0%} of portfolio  {label} ({conv_str})\n"
            f"   Alpha Score: {score_str}  |  Volatility: {vol_str}  |  Max Drawdown: {dd_str}\n"
            f"   Sector: {safe_sector}\n"
        )

    risk_gate = alloc.get("risk_gate", {})
    gate_passed = bool(risk_gate.get("pass", False)) if isinstance(risk_gate, dict) else False
    if not gate_passed:
        lines.append("⚠️ <b>Risk gate FAILED</b> — no new buys today")
    else:
        lines.append("✅ <b>Risk gate passed</b> — buys enabled at market open")

    lines.append("\n📈 Profit target: +12%  |  🛑 Stop-loss: -7%")
    lines.append("⏰ Trader checks every 30 min from 9:35 AM ET")

    _brief_send("\n".join(lines))
