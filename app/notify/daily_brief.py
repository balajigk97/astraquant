"""
Daily morning briefing — top 10 AstraQuant picks sent via Telegram.
Called automatically by trader.py at 9:00 AM ET every market day.
"""
import os, json, glob
from pathlib import Path
from app.notify import telegram as tg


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
        tg.send("⚠️ <b>AstraQuant Daily Brief</b>\nNo allocation data found. Run <code>python main.py --no-llm</code> to generate picks.")
        return

    weights = alloc.get("weights", {})
    meta = alloc.get("position_meta", {})
    created = alloc.get("created_utc", "")[:10]

    # Sort by alpha_score if available, else by weight
    def sort_key(item):
        sym, w = item
        m = meta.get(sym, {})
        return m.get("alpha_score", w * 100)

    top10 = sorted(weights.items(), key=sort_key, reverse=True)[:10]

    lines = [f"📊 <b>AstraQuant Top 10 — {created}</b>\n"]
    for i, (sym, w) in enumerate(top10, 1):
        m = meta.get(sym, {})
        score   = m.get("alpha_score")
        conv    = m.get("conviction")
        vol     = m.get("vol_ann")
        sector  = m.get("sector") or "—"

        score_str = f"{score:.2f}" if score is not None else "—"
        conv_str  = f"{conv:.1f}/5" if conv is not None else "—"
        vol_str   = f"{vol:.0%}" if vol is not None else "—"

        lines.append(
            f"{i}. <b>{sym}</b>  {w:.0%} weight\n"
            f"   Score: {score_str}  |  Conviction: {conv_str}  |  Vol: {vol_str}\n"
            f"   Sector: {sector}"
        )

    risk_gate = alloc.get("risk_gate", {})
    if isinstance(risk_gate, dict) and not risk_gate.get("passed", True):
        lines.append("\n⚠️ Risk gate FAILED — no new buys today")
    else:
        lines.append("\n✅ Risk gate passed — buys enabled")

    lines.append("\n💡 Sell targets: +12% profit | -7% stop-loss")

    tg.send("\n".join(lines))
