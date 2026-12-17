"""
AstraQuant – Core trading logic
Implements sell-on-target, stop-loss, news-filtered buys, and rebalancing.

PDT PROTECTION: Never sell a position that was bought on the same calendar day.
(Pattern Day Trader rule — accounts < $25k get restricted after 4 day trades in 5 days)
"""
from __future__ import annotations

import glob
import json
import os
from datetime import datetime, timezone, date

from app.broker.robinhood import (
    get_positions,
    buy_fractional,
    sell_position,
)
from app.broker.news import get_news_sentiment, llm_sentiment
from app.notify import telegram as tg

_TRADE_LOG_DIR = "outputs/trades"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _today_et() -> str:
    """Return today's date string in US/Eastern time (YYYY-MM-DD)."""
    try:
        import pytz
        et = datetime.now(pytz.timezone("US/Eastern"))
    except Exception:
        et = datetime.now(timezone.utc)
    return et.strftime("%Y-%m-%d")


def _utc_iso_to_et_date(iso_ts: str) -> str | None:
    """Convert an ISO-8601 UTC timestamp (e.g. Robinhood created_at) to US/Eastern YYYY-MM-DD."""
    if not iso_ts:
        return None
    try:
        ts = iso_ts.strip()
        if ts.endswith("Z"):
            ts = ts[:-1] + "+00:00"
        dt = datetime.fromisoformat(ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        try:
            import pytz
            dt = dt.astimezone(pytz.timezone("US/Eastern"))
        except Exception:
            dt = dt.astimezone(timezone.utc)
        return dt.strftime("%Y-%m-%d")
    except Exception:
        return iso_ts[:10] if len(iso_ts) >= 10 else None


def _load_latest_allocation() -> dict | None:
    files = sorted(glob.glob("outputs/allocations/alloc_*.json"), reverse=True)
    if not files:
        return None
    with open(files[0]) as f:
        return json.load(f)


def _log_trade(action: str, symbol: str, details: dict) -> dict:
    entry = {"timestamp_utc": _utc_now(), "action": action, "symbol": symbol, **details}
    try:
        os.makedirs(_TRADE_LOG_DIR, exist_ok=True)
        date_str = _today_et().replace("-", "")
        log_path = os.path.join(_TRADE_LOG_DIR, f"trades_{date_str}.json")
        existing: list = []
        if os.path.exists(log_path):
            try:
                with open(log_path) as f:
                    existing = json.load(f)
            except Exception:
                existing = []
        existing.append(entry)
        with open(log_path, "w") as f:
            json.dump(existing, f, indent=2)
    except Exception as e:
        print(f"  [LOG] Failed to write trade log: {e}")
        tg.alert_error("trade_log", f"{action} {symbol}: {e}")
    return entry


def _check_order(order: dict, action: str, symbol: str) -> bool:
    """Returns True if order succeeded, False if it errored/was rejected."""
    status = order.get("status", "")
    if status == "error":
        err = order.get("error", "unknown")
        print(f"  ⚠️  ORDER FAILED: {action} {symbol} — {err}")
        tg.alert_error(f"order_{action.lower()}", f"{symbol}: {err}")
        return False
    if status == "rejected":
        print(f"  ⚠️  ORDER REJECTED: {action} {symbol}")
        tg.alert_error(f"order_{action.lower()}", f"{symbol}: order rejected")
        return False
    return True


# ── PDT guard ─────────────────────────────────────────────────────────────────

def _get_today_buys_from_log() -> set[str]:
    """Return symbols bought today (US/Eastern) from our local trade log."""
    date_str = _today_et().replace("-", "")
    log_path = os.path.join(_TRADE_LOG_DIR, f"trades_{date_str}.json")
    bought = set()
    if os.path.exists(log_path):
        try:
            with open(log_path) as f:
                entries = json.load(f)
            for e in entries:
                if e.get("action") == "BUY" and not e.get("dry_run", True):
                    bought.add(e["symbol"])
        except Exception:
            pass
    return bought


def _get_today_sells_from_log() -> set[str]:
    """Return symbols sold today (US/Eastern) on live trades so we don't immediately re-buy them."""
    date_str = _today_et().replace("-", "")
    log_path = os.path.join(_TRADE_LOG_DIR, f"trades_{date_str}.json")
    sold = set()
    if os.path.exists(log_path):
        try:
            with open(log_path) as f:
                entries = json.load(f)
            for e in entries:
                if e.get("action") == "SELL" and not e.get("dry_run", True):
                    sold.add(e["symbol"])
        except Exception:
            pass
    return sold


def _get_today_buy_spend_from_log() -> float:
    """Return total dollars already spent on live BUY orders today (US/Eastern)."""
    date_str = _today_et().replace("-", "")
    log_path = os.path.join(_TRADE_LOG_DIR, f"trades_{date_str}.json")
    total = 0.0
    if os.path.exists(log_path):
        try:
            with open(log_path) as f:
                entries = json.load(f)
            for e in entries:
                if e.get("action") == "BUY" and not e.get("dry_run", True):
                    total += float(e.get("dollars") or 0.0)
        except Exception:
            pass
    return total


def _get_today_buys_from_robinhood() -> tuple[set[str], bool]:
    """
    Fetch today's buy orders from Robinhood — catches manually placed orders too.
    Returns (bought_symbols, verified_ok).
    """
    try:
        import robin_stocks.robinhood as rh
        today = _today_et()
        orders = rh.orders.get_all_stock_orders() or []
        bought = set()
        for o in orders:
            created_et = _utc_iso_to_et_date(o.get("created_at") or "")
            side = o.get("side", "")
            state = o.get("state", "")
            if created_et == today and side == "buy" and state in ("filled", "partially_filled", "confirmed", "queued"):
                sym = rh.get_symbol_by_url(o.get("instrument") or "")
                if sym:
                    bought.add(sym)
        return bought, True
    except Exception as e:
        print(f"  [PDT] Failed to verify Robinhood orders: {e}")
        return set(), False


def _pdt_protected_today() -> tuple[set[str], bool]:
    """
    Combined set of symbols bought today — selling any is a day trade.
    Returns (bought_today, rh_verified).
    """
    rh_buys, rh_ok = _get_today_buys_from_robinhood()
    return _get_today_buys_from_log() | rh_buys, rh_ok


# ── Sell logic ────────────────────────────────────────────────────────────────

def check_and_sell(cfg: dict, dry_run: bool = True) -> list[dict]:
    """
    Check every open position for an exit signal.
    PDT PROTECTION: Any symbol bought today is hard-blocked from selling.
    """
    tcfg = cfg.get("trading", {})
    profit_target = tcfg.get("profit_target_pct", 0.12)
    stop_loss     = tcfg.get("stop_loss_pct", 0.07)
    use_llm_news  = tcfg.get("llm_news_sentiment", False)

    allocation = _load_latest_allocation()
    recommended = set(allocation.get("weights", {}).keys()) if allocation else set()

    bought_today, rh_verified = _pdt_protected_today()
    if not rh_verified and not dry_run:
        msg = "Could not verify today's Robinhood orders — skipping all live sells to protect against PDT violation."
        print(f"  [PDT SAFE-FAIL] {msg}")
        tg.alert_error("pdt_guard", msg)
        return []

    if bought_today:
        print(f"  [PDT] Bought today (will NOT sell): {', '.join(sorted(bought_today))}")

    positions = get_positions()
    actions = []

    for pos in positions:
        sym = pos["symbol"]
        pnl = pos["pnl_pct"]
        qty = pos["quantity"]
        price = float(pos.get("current_price") or 0.0)

        if price <= 0.0:
            print(f"  [SKIP] {sym}: current price is $0.00 (unquoted/delisted) — skipping exit check")
            continue

        reason = None
        if pnl >= profit_target:
            reason = f"profit target reached ({pnl:+.1%} ≥ {profit_target:.0%})"
        elif pnl <= -stop_loss:
            reason = f"stop-loss triggered ({pnl:+.1%} ≤ -{stop_loss:.0%})"
        elif sym not in recommended and allocation is not None:
            news = get_news_sentiment(sym)
            score = llm_sentiment(cfg, sym, news["articles"]) if (use_llm_news and news["articles"]) else news["score"]
            if score < 0.25:
                reason = (
                    f"dropped from AstraQuant model "
                    f"(news {score:+.2f} / {news['sentiment']})"
                )

        if not reason:
            continue

        # ── PDT hard block (only when a sell would actually trigger) ──────────
        if sym in bought_today:
            print(f"  [PDT BLOCK] {sym}: bought today — skipping sell ({reason}) to avoid day trade")
            tg.alert_pdt_block(sym, pnl)
            continue

        tag = "[DRY-RUN SELL]" if dry_run else "[SELL]"
        print(f"  {tag} {sym:6s}  pnl={pnl:+.1%}  qty={qty:.4f}  → {reason}")
        order = sell_position(sym, qty, dry_run=dry_run)
        if not _check_order(order, "SELL", sym):
            continue
        tg.alert_sell(sym, pnl, qty, reason, dry_run=dry_run)
        entry = _log_trade("SELL", sym, {
            "reason": reason,
            "quantity": qty,
            "pnl_pct": round(pnl, 4),
            "avg_cost": pos["avg_cost"],
            "current_price": pos["current_price"],
            "order": order,
            "dry_run": dry_run,
        })
        actions.append(entry)

    if not actions:
        print("  No sell signals.")
    return actions


# ── Buy logic ─────────────────────────────────────────────────────────────────

def check_and_buy(
    cfg: dict,
    dry_run: bool = True,
    exclude_symbols: set[str] | None = None,
) -> list[dict]:
    """
    For each AstraQuant-recommended ticker not already held:
      1. Strictly NO MARGIN — only spends real positive cash balance
      2. Respects both portfolio.cash_buffer_min AND trading.max_daily_buy_dollars (default $500)
      3. Checks news sentiment (skip if too negative)
      4. Sizes position by target weight × total equity (capped at max_position_dollars & remaining budget)
      5. Places fractional market buy
    """
    tcfg = cfg.get("trading", {})
    pcfg = cfg.get("portfolio", {})
    min_news_score        = tcfg.get("min_news_score", -0.10)
    max_pos_dollars       = float(tcfg.get("max_position_dollars", 500.0))
    min_pos_dollars       = float(tcfg.get("min_position_dollars", 25.0))
    max_daily_buy_dollars = float(tcfg.get("max_daily_buy_dollars", 500.0))
    use_llm_news          = tcfg.get("llm_news_sentiment", False)
    cash_buffer_min       = float(pcfg.get("cash_buffer_min", 0.05))

    allocation = _load_latest_allocation()
    if not allocation:
        print("  [BUY] No allocation — run python main.py first.")
        return []

    if not allocation.get("risk_gate", {}).get("pass", False):
        reasons = allocation.get("risk_gate", {}).get("fail_reasons", [])
        print("  [BUY] Risk gate FAILED — skipping all buys.")
        tg.alert_risk_gate_fail(reasons)
        return []

    from app.broker.robinhood import get_account_balances
    balances = get_account_balances()
    # Strictly real cash only — NEVER use margin_buying_power
    buying_power  = max(0.0, float(balances.get("cash") or 0.0))
    total_capital = float(balances.get("equity") or 0.0)
    if total_capital <= 0:
        total_capital = buying_power

    min_cash_reserve = total_capital * cash_buffer_min
    cash_after_reserve = max(0.0, buying_power - min_cash_reserve)
    spent_today = 0.0 if dry_run else _get_today_buy_spend_from_log()
    remaining_budget = max(0.0, max_daily_buy_dollars - spent_today)
    deployable_cash = min(cash_after_reserve, remaining_budget)

    held = {p["symbol"] for p in get_positions()}
    sold_today = set(exclude_symbols or set()) | (set() if dry_run else _get_today_sells_from_log())
    target_weights: dict[str, float] = allocation.get("weights", {})
    pos_meta: dict[str, dict] = allocation.get("position_meta", {})
    actions = []

    print(
        f"  Real Cash (No Margin): ${buying_power:,.2f}  |  Reserve ({cash_buffer_min:.0%}): ${min_cash_reserve:,.2f}  "
        f"|  Max Budget: ${max_daily_buy_dollars:,.2f} (spent: ${spent_today:,.2f})  "
        f"|  Deployable: ${deployable_cash:,.2f}"
    )

    if deployable_cash < min_pos_dollars:
        print(f"  [BUY] Deployable cash (${deployable_cash:.2f}) below minimum order (${min_pos_dollars:.2f}) — skipping buys.")
        return []

    # Prioritize highest weight, breaking ties by highest AlphaScore so budget goes to top conviction picks first
    ordered_candidates = sorted(
        target_weights.items(),
        key=lambda x: (round(x[1], 6), float(pos_meta.get(x[0], {}).get("alpha_score", 0.0))),
        reverse=True,
    )

    for sym, weight in ordered_candidates:
        if deployable_cash < min_pos_dollars:
            print(f"  [BUY] Budget/cash limit reached (${deployable_cash:.2f} remaining) — stopping buys.")
            break

        if sym in held:
            print(f"  [SKIP] {sym}: already held")
            continue
        if sym in sold_today:
            print(f"  [SKIP] {sym}: sold earlier today — avoiding same-day re-entry")
            continue

        news = get_news_sentiment(sym)
        score = llm_sentiment(cfg, sym, news["articles"]) if (use_llm_news and news["articles"]) else news["score"]
        if score < min_news_score:
            print(f"  [SKIP] {sym}: news too negative (score={score:+.2f}, '{news['sentiment']}')")
            continue

        dollars = round(min(total_capital * weight, max_pos_dollars, deployable_cash), 2)
        if dollars < min_pos_dollars:
            print(f"  [SKIP] {sym}: size ${dollars:.2f} below minimum ${min_pos_dollars:.2f}")
            continue
        if dollars > deployable_cash + 1e-6:
            print(f"  [SKIP] {sym}: need ${dollars:.2f} but only ${deployable_cash:.2f} deployable cash available")
            continue

        tag = "[DRY-RUN BUY]" if dry_run else "[BUY]"
        print(f"  {tag} {sym:6s}  ${dollars:.2f}  weight={weight:.2%}  news={score:+.2f} ({news['sentiment']})")

        order = buy_fractional(sym, dollars, dry_run=dry_run)
        if not _check_order(order, "BUY", sym):
            continue
        buying_power = round(buying_power - dollars, 2)
        deployable_cash = round(deployable_cash - dollars, 2)

        tg.alert_buy(sym, dollars, weight, score, news["sentiment"], dry_run=dry_run)

        entry = _log_trade("BUY", sym, {
            "dollars": round(dollars, 2),
            "target_weight": round(weight, 4),
            "news_score": round(score, 3),
            "news_sentiment": news["sentiment"],
            "news_headlines": news["articles"][:2],
            "order": order,
            "dry_run": dry_run,
        })
        actions.append(entry)

    if not actions:
        print("  No buy signals (all positions already held or skipped).")
    return actions


# ── Full cycle ────────────────────────────────────────────────────────────────

def run_trading_cycle(cfg: dict) -> dict:
    """One complete trading cycle: check sells → check buys. PDT-safe."""
    tcfg = cfg.get("trading", {})
    dry_run = tcfg.get("paper_trading", True)
    mode = "PAPER" if dry_run else "LIVE"

    print(f"\n{'='*56}")
    print(f"  AstraQuant Trading Cycle  |  {mode} MODE  |  {_utc_now()}")
    print(f"{'='*56}")

    print("\n── Checking exits (PDT-safe) ───────────────────────")
    sells = check_and_sell(cfg, dry_run=dry_run)
    sold_syms = {s["symbol"] for s in sells if s.get("symbol")}

    print("\n── Checking entries ────────────────────────────────")
    buys = check_and_buy(cfg, dry_run=dry_run, exclude_symbols=sold_syms)

    # Send cycle summary to Telegram
    from app.broker.robinhood import get_account_balances
    bal = get_account_balances()
    tg.alert_cycle_summary(len(sells), len(buys), bal["cash"], bal["equity"], mode)

    summary = {
        "timestamp_utc": _utc_now(),
        "mode": mode,
        "sells": len(sells),
        "buys": len(buys),
        "actions": sells + buys,
    }
    print(f"\n  Cycle complete: {len(sells)} sell(s), {len(buys)} buy(s)  [{mode}]")
    return summary
