#!/usr/bin/env python3
"""
AstraQuant – Autonomous Trader Daemon

Monitors Robinhood positions every N minutes during market hours and:
  • Sells positions that hit profit target (default 12%) or stop-loss (default -7%)
  • Sells positions dropped from the AstraQuant model (if news not strongly positive)
  • Buys new recommended positions filtered by news sentiment
  • PDT protection: never sells a position bought on the same day
  • Sends Telegram notifications for every trade and daily summary

Usage:
    python trader.py                   # Paper-trading daemon (safe default)
    python trader.py --live            # LIVE trading (real orders)
    python trader.py --once            # Single cycle and exit (paper)
    python trader.py --once --live     # Single live cycle
    python trader.py --status          # Print account status and exit
"""
from __future__ import annotations

import argparse
import os
import sys
import time
import threading
from datetime import datetime

try:
    import pytz
    EASTERN = pytz.timezone("US/Eastern")
except ImportError:
    EASTERN = None

from dotenv import load_dotenv
load_dotenv()   # read .env before anything else

from app.utils import load_config
from app.broker import robinhood as rh_client
from app.broker.trader import run_trading_cycle
from app.notify import telegram as tg
from app.notify.daily_brief import send_daily_brief
from app.notify.news_monitor import run_news_monitor_loop


BANNER = """
╔══════════════════════════════════════════════════════════╗
║  AstraQuant – Autonomous Trader                          ║
║  Robinhood integration: news-filtered buy/sell engine    ║
╚══════════════════════════════════════════════════════════╝
"""

_OPEN_H,  _OPEN_M   = 9,  35   # 9:35 AM ET (skip first 5 min of open)
_CLOSE_H, _CLOSE_M  = 15, 30   # 3:30 PM ET (stop 30 min before close)
_REGEN_H, _REGEN_M  = 8,  30   # 8:30 AM ET — regenerate fresh picks
_BRIEF_H, _BRIEF_M  = 9,   0   # 9:00 AM ET — daily brief sent before open
_market_was_open   = False      # track open/close transitions for alerts
_brief_sent_today: str = ""     # track date of last brief to avoid duplicates
_regen_done_today: str = ""     # track date of last model regen to avoid duplicates


def is_market_open() -> bool:
    if EASTERN is None:
        return True
    now = datetime.now(EASTERN)
    if now.weekday() >= 5:
        return False
    t_open  = now.replace(hour=_OPEN_H,  minute=_OPEN_M,  second=0, microsecond=0)
    t_close = now.replace(hour=_CLOSE_H, minute=_CLOSE_M, second=0, microsecond=0)
    return t_open <= now <= t_close


def parse_args():
    p = argparse.ArgumentParser(description="AstraQuant Autonomous Trader")
    p.add_argument("--once",   action="store_true", help="Run one cycle and exit")
    p.add_argument("--live",   action="store_true", help="Enable LIVE trading (default: paper)")
    p.add_argument("--status", action="store_true", help="Print account status and exit")
    p.add_argument("--config", default="config.yaml")
    return p.parse_args()


def do_login() -> bool:
    username = os.getenv("ROBINHOOD_USERNAME", "").strip()
    password = os.getenv("ROBINHOOD_PASSWORD", "").strip()
    if not username or not password:
        print("❌  Set ROBINHOOD_USERNAME and ROBINHOOD_PASSWORD in .env")
        return False
    print(f"  Logging in as {username} …")
    mfa = os.getenv("ROBINHOOD_MFA_CODE", "").strip() or None
    ok = rh_client.login(username, password, mfa_code=mfa)
    if not ok and not mfa:
        mfa = input("  Enter your Robinhood 2FA/MFA code (or Enter to skip): ").strip()
        if mfa:
            ok = rh_client.login(username, password, mfa_code=mfa)
    return ok


def print_status():
    bal = rh_client.get_account_balances()
    positions = rh_client.get_positions()

    print(f"\n{'─'*54}")
    print(f"  Cash (spendable):    ${bal['cash']:>10,.2f}")
    print(f"  Stocks (mkt value):  ${bal['market_value']:>10,.2f}")
    print(f"  Total Equity:        ${bal['equity']:>10,.2f}")
    print(f"  (Margin BP, unused): ${bal['margin_buying_power']:>10,.2f}")
    print(f"{'─'*54}")

    if positions:
        print(f"\n  Open Positions ({len(positions)}):")
        print(f"  {'Symbol':8s} {'Qty':>8s} {'Cost':>8s} {'Price':>8s} {'P&L':>8s}  {'Value':>9s}")
        print(f"  {'─'*8} {'─'*8} {'─'*8} {'─'*8} {'─'*8}  {'─'*9}")
        for p in sorted(positions, key=lambda x: -x["pnl_pct"]):
            pnl_str = f"{p['pnl_pct']:+.1%}"
            print(f"  {p['symbol']:8s} {p['quantity']:>8.3f} {p['avg_cost']:>8.2f} "
                  f"{p['current_price']:>8.2f} {pnl_str:>8s}  ${p['market_value']:>8,.2f}")
    else:
        print("\n  No open positions.")
    print()
    return bal, positions


def main():
    global _market_was_open
    print(BANNER)
    args = parse_args()
    cfg = load_config(args.config)

    cfg.setdefault("trading", {})
    if args.live:
        cfg["trading"]["paper_trading"] = False
        print("⚠️   LIVE TRADING MODE — real orders will be placed on Robinhood!\n")
    else:
        cfg["trading"]["paper_trading"] = True
        print("ℹ️   PAPER TRADING MODE — simulated orders only.\n"
              "    Run with --live to enable real trading.\n")

    print("[ AUTH ] Connecting to Robinhood …")
    if not do_login():
        print("❌  Login failed. Check your .env credentials.")
        sys.exit(1)
    print("  ✅  Connected.\n")

    bal, positions = print_status()

    if args.status:
        rh_client.logout()
        return

    interval_min = cfg["trading"].get("check_interval_minutes", 30)
    mode = "LIVE" if args.live else "PAPER"

    if args.once:
        if not is_market_open():
            print("⚠️   Market is currently closed — running cycle anyway (--once mode).\n")
        run_trading_cycle(cfg)
    else:
        # Start real-time news monitor in background thread
        news_thread = threading.Thread(
            target=run_news_monitor_loop, args=(15,), daemon=True, name="news-monitor"
        )
        news_thread.start()
        print("[NEWS] Real-time news monitor started (every 15 min).")

        # Notify Telegram that daemon started
        tg.alert_daemon_started(mode, interval_min)
        if not tg.enabled():
            print("[TG] Telegram not configured — add TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID to .env for phone alerts.")

        print(f"[DAEMON] Checking every {interval_min} min during market hours (9:35–15:30 ET).")
        print("[DAEMON] Press Ctrl+C to stop.\n")

        try:
            while True:
                global _brief_sent_today, _regen_done_today
                open_now = is_market_open()
                now_et = datetime.now(EASTERN) if EASTERN else datetime.now()
                today_str = now_et.strftime("%Y-%m-%d")

                # Regenerate picks at 8:30 AM ET (once per day, weekdays only)
                if (EASTERN and now_et.weekday() < 5
                        and now_et.hour == _REGEN_H and now_et.minute < _REGEN_M + interval_min
                        and _regen_done_today != today_str):
                    print("[DAEMON] Regenerating AstraQuant picks for today …")
                    try:
                        import subprocess
                        subprocess.run(
                            [sys.executable, "main.py", "--no-llm"],
                            cwd=os.path.dirname(os.path.abspath(__file__)),
                            timeout=300,
                        )
                        _regen_done_today = today_str
                        print("[DAEMON] Picks regenerated successfully.")
                    except Exception as e:
                        print(f"[DAEMON] Pick regen failed: {e}")

                # Daily brief at 9:00 AM ET (once per day, weekdays only)
                if (EASTERN and now_et.weekday() < 5
                        and now_et.hour == _BRIEF_H and now_et.minute < _BRIEF_M + interval_min
                        and _brief_sent_today != today_str):
                    print("[DAEMON] Sending daily top-10 brief via Telegram …")
                    send_daily_brief()
                    _brief_sent_today = today_str

                # Market-open transition alert
                if open_now and not _market_was_open:
                    bal2 = rh_client.get_account_balances()
                    pos2 = rh_client.get_positions()
                    tg.alert_market_open(bal2["equity"], bal2["cash"], len(pos2))
                    _market_was_open = True

                if open_now:
                    run_trading_cycle(cfg)
                else:
                    _market_was_open = False
                    tz_label = "ET" if EASTERN else "local"
                    now_str = now_et.strftime("%H:%M")
                    print(f"[DAEMON] Market closed ({now_str} {tz_label}) — sleeping {interval_min} min …")

                time.sleep(interval_min * 60)
        except KeyboardInterrupt:
            print("\n[DAEMON] Stopped by user.")
            tg.send("🛑 <b>AstraQuant Daemon stopped</b> (manual)")

    rh_client.logout()
    print("[TRADER] Done.")


if __name__ == "__main__":
    main()
