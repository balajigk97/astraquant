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
import signal
import subprocess
import sys
import time
import threading
import traceback
from datetime import datetime

from app.market_hours import (
    EASTERN,
    is_market_open as _nyse_is_market_open,
    is_trading_day,
    now_eastern,
)

_shutdown = threading.Event()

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
    return _nyse_is_market_open()


def parse_args():
    p = argparse.ArgumentParser(description="AstraQuant Autonomous Trader")
    p.add_argument("--once",   action="store_true", help="Run one cycle and exit")
    p.add_argument("--live",   action="store_true", help="Force LIVE trading (overrides config.yaml)")
    p.add_argument("--paper",  action="store_true", help="Force PAPER trading (overrides config.yaml)")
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


def _install_signal_handlers():
    """Handle SIGTERM (launchd/systemd stop) as a clean shutdown."""
    def _on_term(signum, frame):
        print(f"\n[DAEMON] Received signal {signum} — shutting down …")
        _shutdown.set()
    signal.signal(signal.SIGTERM, _on_term)
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, _on_term)


def _start_news_thread() -> threading.Thread:
    t = threading.Thread(
        target=run_news_monitor_loop, args=(15,), daemon=True, name="news-monitor"
    )
    t.start()
    print("[NEWS] Real-time news monitor started (every 15 min).")
    return t


def _ensure_news_thread(thread: threading.Thread) -> threading.Thread:
    """Restart the news thread if it died."""
    if thread.is_alive():
        return thread
    print("[NEWS] Monitor thread died — restarting …")
    tg.alert_error("news_monitor", "Thread died and was restarted")
    return _start_news_thread()


def _run_pick_regen(today_str: str) -> str:
    """Run main.py with fresh market data to regenerate picks. Returns today_str on success, empty on failure."""
    print("[DAEMON] Regenerating AstraQuant picks for today …")
    try:
        result = subprocess.run(
            [sys.executable, "main.py", "--no-llm", "--refresh"],
            cwd=os.path.dirname(os.path.abspath(__file__)),
            timeout=600,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            err = (result.stderr or result.stdout or "unknown error")[-500:]
            print(f"[DAEMON] Pick regen exited with code {result.returncode}: {err}")
            tg.alert_error("pick_regen", f"exit code {result.returncode}: {err}")
            return ""
        print("[DAEMON] Picks regenerated successfully.")
        return today_str
    except subprocess.TimeoutExpired:
        print("[DAEMON] Pick regen timed out (600s limit)")
        tg.alert_error("pick_regen", "Timed out after 600s")
        return ""
    except Exception as e:
        print(f"[DAEMON] Pick regen failed: {e}")
        tg.alert_error("pick_regen", str(e))
        return ""


def main():
    global _market_was_open
    print(BANNER)
    args = parse_args()
    cfg = load_config(args.config)

    cfg.setdefault("trading", {})
    if args.live and args.paper:
        print("❌  Cannot specify both --live and --paper.")
        sys.exit(1)
    if args.live:
        cfg["trading"]["paper_trading"] = False
    elif args.paper:
        cfg["trading"]["paper_trading"] = True
    is_live = not bool(cfg["trading"].get("paper_trading", True))

    if is_live:
        print("⚠️   LIVE TRADING MODE — real orders will be placed on Robinhood!\n")
    else:
        print("ℹ️   PAPER TRADING MODE — simulated orders only.\n"
              "    Run with --live (or set trading.paper_trading: false) to enable real trading.\n")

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
    mode = "LIVE" if is_live else "PAPER"

    if args.once:
        if not is_market_open():
            print("⚠️   Market is currently closed — running cycle anyway (--once mode).\n")
        run_trading_cycle(cfg)
    else:
        _install_signal_handlers()

        news_thread = _start_news_thread()

        tg.alert_daemon_started(mode, interval_min)
        if not tg.enabled():
            print("[TG] Telegram not configured — add TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID to .env for phone alerts.")

        print(f"[DAEMON] Checking every {interval_min} min during market hours (9:35–15:30 ET).")
        print("[DAEMON] Press Ctrl+C to stop.\n")

        consecutive_errors = 0
        regen_attempts_date = ""
        regen_attempts = 0

        while not _shutdown.is_set():
            try:
                global _brief_sent_today, _regen_done_today
                open_now = is_market_open()
                now_et = now_eastern()
                today_str = now_et.strftime("%Y-%m-%d")
                now_mins = now_et.hour * 60 + now_et.minute
                trading_today = is_trading_day(now_et.date())

                if regen_attempts_date != today_str:
                    regen_attempts_date = today_str
                    regen_attempts = 0

                news_thread = _ensure_news_thread(news_thread)

                # Regenerate picks between 8:30 AM and 9:35 AM ET (once per trading day, max 2 retries)
                if (EASTERN and trading_today
                        and (_REGEN_H * 60 + _REGEN_M) <= now_mins < (_OPEN_H * 60 + _OPEN_M)
                        and _regen_done_today != today_str
                        and regen_attempts < 2):
                    regen_attempts += 1
                    _regen_done_today = _run_pick_regen(today_str)

                # Daily brief between 9:00 AM and 9:35 AM ET (once per trading day)
                if (EASTERN and trading_today
                        and (_BRIEF_H * 60 + _BRIEF_M) <= now_mins < (_OPEN_H * 60 + _OPEN_M)
                        and _brief_sent_today != today_str):
                    print("[DAEMON] Sending daily top-10 brief via Telegram …")
                    try:
                        send_daily_brief()
                    except Exception as e:
                        print(f"[DAEMON] Daily brief failed: {e}")
                        tg.alert_error("daily_brief", str(e))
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

                consecutive_errors = 0

            except KeyboardInterrupt:
                break
            except Exception:
                consecutive_errors += 1
                tb = traceback.format_exc()
                print(f"[DAEMON] Loop error #{consecutive_errors}:\n{tb}")
                tg.alert_error("daemon_loop", tb[-500:])
                if consecutive_errors >= 5:
                    backoff = min(consecutive_errors * 60, 600)
                    print(f"[DAEMON] {consecutive_errors} consecutive errors — backing off {backoff}s")
                    _shutdown.wait(backoff)
                    continue

            _shutdown.wait(interval_min * 60)

        print("\n[DAEMON] Shutting down …")
        tg.send("🛑 <b>AstraQuant Daemon stopped</b>")

    rh_client.logout()
    print("[TRADER] Done.")


if __name__ == "__main__":
    main()
