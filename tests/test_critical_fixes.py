"""Verification tests for AstraQuant critical bug fixes.

Works with both `python3 -m unittest discover -s tests` and `pytest`,
even in minimal environments without third-party packages installed.
"""
from __future__ import annotations

import importlib
import json
import os
import sys
import tempfile
import types
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ensure_stub_module(name: str, attrs: dict | None = None):
    """Install a lightweight stub module only if the real package isn't installed."""
    if name in sys.modules:
        return sys.modules[name]
    try:
        return importlib.import_module(name)
    except ImportError:
        parts = name.split(".")
        parent = None
        for idx in range(len(parts)):
            sub = ".".join(parts[: idx + 1])
            if sub not in sys.modules:
                mod = types.ModuleType(sub)
                sys.modules[sub] = mod
                if parent is not None:
                    setattr(parent, parts[idx], mod)
            parent = sys.modules[sub]
        mod = sys.modules[name]
        for k, v in (attrs or {}).items():
            setattr(mod, k, v)
        return mod


# Ensure lightweight stubs for optional external deps if running outside .venv
_ensure_stub_module("requests", {"post": mock.MagicMock(), "get": mock.MagicMock(), "exceptions": types.SimpleNamespace(Timeout=TimeoutError)})
_ensure_stub_module("yfinance", {"Ticker": mock.MagicMock(), "download": mock.MagicMock()})
_ensure_stub_module("dotenv", {"load_dotenv": lambda *a, **kw: True})
_ensure_stub_module("yaml", {"safe_load": lambda *a, **kw: {}})


class TestRobinhoodOrdersAndBroker(unittest.TestCase):
    def test_parse_order_response_detects_silent_api_errors(self):
        from app.broker import robinhood as rh_mod

        # None response
        res = rh_mod._parse_order_response(None, "AAPL", dollars=100.0)
        self.assertEqual(res["status"], "error")

        # Robinhood error dict without raising
        res = rh_mod._parse_order_response({"detail": "Insufficient buying power"}, "AAPL", dollars=100.0)
        self.assertEqual(res["status"], "error")
        self.assertIn("Insufficient buying power", res["error"])

        # Missing order id
        res = rh_mod._parse_order_response({"state": "queued"}, "AAPL", dollars=100.0)
        self.assertEqual(res["status"], "error")

        # Rejected state
        res = rh_mod._parse_order_response({"id": "ord-1", "state": "rejected"}, "AAPL", dollars=100.0)
        self.assertEqual(res["status"], "rejected")

        # Valid submitted order
        res = rh_mod._parse_order_response({"id": "ord-2", "state": "confirmed"}, "AAPL", dollars=100.0)
        self.assertEqual(res["status"], "submitted")
        self.assertEqual(res["order_id"], "ord-2")

    def test_robinhood_broker_place_order_calls_real_functions(self):
        from app.broker.robinhood_broker import RobinhoodBroker
        from app.broker import robinhood as rh_mod

        broker = RobinhoodBroker()

        # Dry run
        dry = broker.place_order("AAPL", "buy", 125.456, dry_run=True)
        self.assertEqual(dry["status"], "paper_simulated")
        self.assertEqual(dry["dollars"], 125.46)

        # Invalid side
        bad = broker.place_order("AAPL", "short", 100.0, dry_run=False)
        self.assertEqual(bad["status"], "error")

        # Live buy & sell delegate to buy_fractional and sell_fractional_by_price
        with mock.patch.object(rh_mod, "buy_fractional", return_value={"status": "submitted", "order_id": "b1"}) as m_buy, \
             mock.patch.object(rh_mod, "sell_fractional_by_price", return_value={"status": "submitted", "order_id": "s1"}) as m_sell:
            res_b = broker.place_order("NVDA", "buy", 250.0, dry_run=False)
            res_s = broker.place_order("NVDA", "sell", 250.0, dry_run=False)
            self.assertEqual(res_b["order_id"], "b1")
            self.assertEqual(res_s["order_id"], "s1")
            m_buy.assert_called_once_with("NVDA", 250.0, dry_run=False)
            m_sell.assert_called_once_with("NVDA", 250.0, dry_run=False)


class TestNewsAndLLM(unittest.TestCase):
    def test_llm_sentiment_passes_three_args_and_ignores_error_strings(self):
        from app.broker import news
        from app.agents import llm

        cfg = {"llm": {"enabled": True, "provider": "ollama"}}

        # Proper 3-argument call returns parsed float
        with mock.patch.object(llm, "call_llm", return_value="0.65") as m_call:
            score = news.llm_sentiment(cfg, "AAPL", ["Apple beats earnings"])
            self.assertAlmostEqual(score, 0.65)
            self.assertEqual(len(m_call.call_args.args), 3)

        # Error string containing HTTP 404 must NOT parse as 404 -> +1.0
        with mock.patch.object(llm, "call_llm", return_value="[LLM unavailable: HTTP Error 404]"):
            score = news.llm_sentiment(cfg, "AAPL", ["Apple beats earnings"])
            self.assertEqual(score, 0.0)

        # Empty headlines short-circuit
        with mock.patch.object(llm, "call_llm") as m_call:
            self.assertEqual(news.llm_sentiment(cfg, "AAPL", []), 0.0)
            m_call.assert_not_called()


class TestNotifications(unittest.TestCase):
    def test_daily_brief_reads_pass_key_and_scales_conviction_10(self):
        from app.notify import daily_brief

        fake_alloc = {
            "created_utc": "2026-12-17T13:00:00+00:00",
            "weights": {"AT&T": 0.05},
            "position_meta": {
                "AT&T": {
                    "alpha_score": 1.25,
                    "conviction": 8.0,
                    "vol_ann": 0.22,
                    "max_dd": -0.15,
                    "sector": "Tech & <Media>",
                }
            },
            "risk_gate": {"pass": False, "fail_reasons": ["MaxDD exceeded"]},
        }

        sent = []
        with mock.patch.object(daily_brief, "_latest_alloc", return_value=fake_alloc), \
             mock.patch.object(daily_brief, "_brief_send", side_effect=lambda txt: sent.append(txt)):
            daily_brief.send_daily_brief()

        self.assertEqual(len(sent), 1)
        msg = sent[0]
        self.assertIn("Risk gate FAILED", msg)
        self.assertIn("8.0/10", msg)
        self.assertIn("AT&amp;T", msg)
        self.assertIn("Tech &amp; &lt;Media&gt;", msg)

    def test_telegram_escapes_html_in_errors_and_reasons(self):
        from app.notify import telegram as tg

        sent = []
        with mock.patch.object(tg, "send", side_effect=lambda txt, **kw: sent.append(txt)):
            tg.alert_error("daemon_loop", "File <module> failed & crashed")
            tg.alert_sell("AAPL", -0.08, 2.0, "stop-loss < -7% & bad news", dry_run=False)

        self.assertIn("&lt;module&gt; failed &amp; crashed", sent[0])
        self.assertIn("stop-loss &lt; -7% &amp; bad news", sent[1])

    def test_news_monitor_market_hours_has_upper_bound_and_bounded_seen(self):
        from app.notify import news_monitor

        class FakeDT(datetime):
            _fixed = datetime(2026, 12, 17, 17, 0, 0)

            @classmethod
            def now(cls, tz=None):
                return cls._fixed

        with mock.patch.object(news_monitor, "EASTERN", object()), \
             mock.patch.object(news_monitor, "datetime", FakeDT):
            # 5:00 PM ET should be False (market closed)
            FakeDT._fixed = datetime(2026, 12, 17, 17, 0, 0)
            self.assertFalse(news_monitor.is_market_hours())
            # 10:30 AM ET weekday should be True
            FakeDT._fixed = datetime(2026, 12, 17, 10, 30, 0)
            self.assertTrue(news_monitor.is_market_hours())

        # Hyphenated word now matches
        self.assertGreater(news_monitor._score("Company posts record-breaking quarter"), 0.0)


class TestTraderPDTAndSizing(unittest.TestCase):
    def test_utc_iso_to_et_date(self):
        from app.broker import trader as tr

        # 2026-12-17T01:30:00Z is 2026-12-16 20:30 EST (or UTC if pytz absent)
        res = tr._utc_iso_to_et_date("2026-12-17T15:30:00Z")
        self.assertEqual(res, "2026-12-17")
        self.assertIsNone(tr._utc_iso_to_et_date(""))

    def test_pdt_only_blocks_when_sell_triggers_and_ignores_failed_sells(self):
        from app.broker import trader as tr

        cfg = {"trading": {"profit_target_pct": 0.12, "stop_loss_pct": 0.07}}
        alloc = {"weights": {"AAPL": 0.05, "MSFT": 0.05}, "risk_gate": {"pass": True}}
        positions = [
            # Bought today, NO sell trigger (+1%) -> must NOT send PDT alert
            {"symbol": "AAPL", "pnl_pct": 0.01, "quantity": 1.0, "avg_cost": 100.0, "current_price": 101.0},
            # Not bought today, hits profit target (+15%), but sell order fails -> must NOT log or alert_sell
            {"symbol": "MSFT", "pnl_pct": 0.15, "quantity": 1.0, "avg_cost": 100.0, "current_price": 115.0},
        ]

        with mock.patch.object(tr, "_load_latest_allocation", return_value=alloc), \
             mock.patch.object(tr, "_pdt_protected_today", return_value=({"AAPL"}, True)), \
             mock.patch.object(tr, "get_positions", return_value=positions), \
             mock.patch.object(tr, "sell_position", return_value={"status": "error", "error": "rejected"}), \
             mock.patch.object(tr.tg, "alert_pdt_block") as m_pdt_alert, \
             mock.patch.object(tr.tg, "alert_sell") as m_sell_alert, \
             mock.patch.object(tr.tg, "alert_error") as m_err_alert, \
             mock.patch.object(tr, "_log_trade") as m_log:
            actions = tr.check_and_sell(cfg, dry_run=False)

        self.assertEqual(actions, [])
        m_pdt_alert.assert_not_called()
        m_sell_alert.assert_not_called()
        m_err_alert.assert_called_once()
        m_log.assert_not_called()

    def test_pdt_fails_closed_in_live_mode_when_rh_unverified(self):
        from app.broker import trader as tr

        cfg = {"trading": {"profit_target_pct": 0.12, "stop_loss_pct": 0.07}}
        with mock.patch.object(tr, "_load_latest_allocation", return_value={"weights": {}}), \
             mock.patch.object(tr, "_pdt_protected_today", return_value=(set(), False)), \
             mock.patch.object(tr, "sell_position") as m_sell, \
             mock.patch.object(tr.tg, "alert_error") as m_err:
            actions = tr.check_and_sell(cfg, dry_run=False)

        self.assertEqual(actions, [])
        m_sell.assert_not_called()
        m_err.assert_called_once()

    def test_check_and_buy_enforces_no_margin_and_500_total_budget_cap(self):
        from app.broker import trader as tr
        from app.broker import robinhood as rh_mod

        cfg = {
            "portfolio": {"cash_buffer_min": 0.05},
            "trading": {
                "no_margin": True,
                "max_daily_buy_dollars": 500.0,
                "min_news_score": -0.10,
                "max_position_dollars": 500.0,
                "min_position_dollars": 25.0,
            },
        }
        # 6 stocks × 5% on $2,305.83 equity = $115.29 each ($691.74 uncapped),
        # but total spend MUST cap at <= $500.00 from real cash (never margin).
        alloc = {
            "weights": {f"S{i}": 0.05 for i in range(6)},
            "risk_gate": {"pass": True},
        }
        balances = {"cash": 878.18, "equity": 2305.83, "market_value": 1427.65, "margin_buying_power": 2904.57}

        with mock.patch.object(tr, "_load_latest_allocation", return_value=alloc), \
             mock.patch.object(rh_mod, "get_account_balances", return_value=balances), \
             mock.patch.object(tr, "get_positions", return_value=[]), \
             mock.patch.object(tr, "get_news_sentiment", return_value={"score": 0.1, "sentiment": "neutral", "articles": []}), \
             mock.patch.object(tr, "buy_fractional", return_value={"status": "DRY_RUN"}), \
             mock.patch.object(tr.tg, "alert_buy"), \
             mock.patch.object(tr, "_log_trade", side_effect=lambda a, s, d: {"action": a, "symbol": s, **d}):
            actions = tr.check_and_buy(cfg, dry_run=True)

        total_spent = sum(a["dollars"] for a in actions)
        self.assertLessEqual(total_spent, 500.0 + 1e-6)
        self.assertAlmostEqual(total_spent, 500.0, places=2)

    def test_check_and_buy_never_uses_margin_when_cash_is_zero(self):
        from app.broker import trader as tr
        from app.broker import robinhood as rh_mod

        cfg = {
            "portfolio": {"cash_buffer_min": 0.05},
            "trading": {"no_margin": True, "max_daily_buy_dollars": 500.0, "min_position_dollars": 25.0},
        }
        alloc = {"weights": {"AAPL": 0.05}, "risk_gate": {"pass": True}}
        # $0 real cash, $5,000 margin buying power -> MUST NOT buy anything
        balances = {"cash": 0.0, "equity": 2000.0, "market_value": 2000.0, "margin_buying_power": 5000.0}

        with mock.patch.object(tr, "_load_latest_allocation", return_value=alloc), \
             mock.patch.object(rh_mod, "get_account_balances", return_value=balances), \
             mock.patch.object(tr, "get_positions", return_value=[]), \
             mock.patch.object(tr, "buy_fractional") as m_buy:
            actions = tr.check_and_buy(cfg, dry_run=False)

        self.assertEqual(actions, [])
        m_buy.assert_not_called()

    def test_check_and_buy_prioritizes_alpha_on_tied_weights_and_skips_sold_today(self):
        from app.broker import trader as tr
        from app.broker import robinhood as rh_mod

        cfg = {
            "portfolio": {"cash_buffer_min": 0.05},
            "trading": {
                "no_margin": True,
                "max_daily_buy_dollars": 200.0,
                "min_news_score": -0.10,
                "max_position_dollars": 200.0,
                "min_position_dollars": 25.0,
            },
        }
        # All tied at 5% weight; TOP has highest alpha, SOLD was just sold on stop-loss
        alloc = {
            "weights": {"LOW": 0.05, "SOLD": 0.05, "TOP": 0.05},
            "position_meta": {
                "LOW": {"alpha_score": 0.5},
                "SOLD": {"alpha_score": 4.0},
                "TOP": {"alpha_score": 3.5},
            },
            "risk_gate": {"pass": True},
        }
        balances = {"cash": 1000.0, "equity": 4000.0, "market_value": 3000.0, "margin_buying_power": 2000.0}

        with mock.patch.object(tr, "_load_latest_allocation", return_value=alloc), \
             mock.patch.object(rh_mod, "get_account_balances", return_value=balances), \
             mock.patch.object(tr, "get_positions", return_value=[]), \
             mock.patch.object(tr, "get_news_sentiment", return_value={"score": 0.1, "sentiment": "neutral", "articles": []}), \
             mock.patch.object(tr, "buy_fractional", return_value={"status": "DRY_RUN"}), \
             mock.patch.object(tr.tg, "alert_buy"), \
             mock.patch.object(tr, "_log_trade", side_effect=lambda a, s, d: {"action": a, "symbol": s, **d}):
            actions = tr.check_and_buy(cfg, dry_run=True, exclude_symbols={"SOLD"})

        self.assertEqual([a["symbol"] for a in actions], ["TOP"])

    def test_check_and_sell_skips_zero_price_unquoted_positions(self):
        from app.broker import trader as tr

        cfg = {"trading": {"profit_target_pct": 0.12, "stop_loss_pct": 0.07}}
        positions = [
            {"symbol": "CLEUF", "pnl_pct": -1.0, "quantity": 10.0, "avg_cost": 553.36, "current_price": 0.0},
        ]
        with mock.patch.object(tr, "_load_latest_allocation", return_value={"weights": {}}), \
             mock.patch.object(tr, "_pdt_protected_today", return_value=(set(), True)), \
             mock.patch.object(tr, "get_positions", return_value=positions), \
             mock.patch.object(tr, "sell_position") as m_sell:
            actions = tr.check_and_sell(cfg, dry_run=False)

        self.assertEqual(actions, [])
        m_sell.assert_not_called()


class TestDaemonAndConfigHygiene(unittest.TestCase):
    def test_pick_regen_passes_refresh_and_returns_empty_on_failure(self):
        import trader as daemon

        fake_fail = types.SimpleNamespace(returncode=1, stderr="boom", stdout="")
        with mock.patch.object(daemon.subprocess, "run", return_value=fake_fail) as m_run, \
             mock.patch.object(daemon.tg, "alert_error"):
            res = daemon._run_pick_regen("2026-12-17")

        self.assertEqual(res, "")
        cmd = m_run.call_args.args[0]
        self.assertIn("--refresh", cmd)

    def test_requirements_and_gitignore_hygiene(self):
        reqs = (ROOT / "requirements.txt").read_text(encoding="utf-8")
        self.assertIn("bcrypt", reqs)
        self.assertIn("cryptography", reqs)
        self.assertIn("alpaca-py", reqs)
        self.assertIn("google-genai", reqs)

        gi = (ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("data/users.db", gi)
        self.assertIn("data/.fernet.key", gi)


if __name__ == "__main__":
    unittest.main()
