"""Verification tests for AstraQuant quant, calendar, cache, LLM, and broker upgrades."""
from __future__ import annotations

import os
import sys
import tempfile
import types
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Reuse lightweight stubs when running outside .venv
from tests.test_critical_fixes import _ensure_stub_module

_ensure_stub_module("pandas", {"DataFrame": object, "Series": object, "MultiIndex": object})
_ensure_stub_module("numpy", {"nan": float("nan")})


class TestNYSEMarketHours(unittest.TestCase):
    def test_2026_nyse_holidays_and_observance(self):
        from app.market_hours import nyse_holidays, is_trading_day

        h = nyse_holidays(2026)
        expected = {
            date(2026, 1, 1),    # New Year's Day
            date(2026, 1, 19),   # MLK Day
            date(2026, 2, 16),   # Presidents' Day
            date(2026, 4, 3),    # Good Friday
            date(2026, 5, 25),   # Memorial Day
            date(2026, 6, 19),   # Juneteenth
            date(2026, 7, 3),    # Independence Day observed (Jul 4 is Sat)
            date(2026, 9, 7),    # Labor Day
            date(2026, 11, 26),  # Thanksgiving
            date(2026, 12, 25),  # Christmas
        }
        self.assertEqual(h, expected)
        for d in expected:
            self.assertFalse(is_trading_day(d), f"{d} should be a holiday")

        # Regular Thursday
        self.assertTrue(is_trading_day(date(2026, 12, 17)))
        # Saturday / Sunday
        self.assertFalse(is_trading_day(date(2026, 12, 19)))
        self.assertFalse(is_trading_day(date(2026, 12, 20)))

    def test_early_close_sessions(self):
        from app.market_hours import (
            nyse_early_closes,
            is_market_open,
            is_news_monitor_active,
        )

        early = nyse_early_closes(2026)
        self.assertIn(date(2026, 11, 27), early)   # Black Friday
        self.assertIn(date(2026, 12, 24), early)   # Christmas Eve
        # Jul 3, 2026 is observed Jul 4 holiday, so NOT an early close day
        self.assertNotIn(date(2026, 7, 3), early)

        # Black Friday: open at 12:15 PM ET, closed by 12:45 PM ET (1:00 PM close - 30 min buffer)
        self.assertTrue(is_market_open(datetime(2026, 11, 27, 12, 15)))
        self.assertFalse(is_market_open(datetime(2026, 11, 27, 12, 45)))
        self.assertTrue(is_news_monitor_active(datetime(2026, 11, 27, 13, 10)))
        self.assertFalse(is_news_monitor_active(datetime(2026, 11, 27, 14, 0)))

        # Holiday (Thanksgiving): closed all day
        self.assertFalse(is_market_open(datetime(2026, 11, 26, 11, 0)))
        self.assertFalse(is_news_monitor_active(datetime(2026, 11, 26, 11, 0)))


class TestDataCacheAndUniverseHygiene(unittest.TestCase):
    def test_price_cache_key_prevents_poisoning_and_checks_ttl(self):
        from app.data import ingest

        cfg = {"data": {"start_date": "2020-01-01", "end_date": None, "price_interval": "1d"}}
        k1 = ingest._price_cache_filename(cfg, ["AAPL", "MSFT"])
        k2 = ingest._price_cache_filename(cfg, ["msft", "aapl"])
        k3 = ingest._price_cache_filename(cfg, ["AAPL", "MSFT", "NVDA"])

        self.assertEqual(k1, k2)
        self.assertNotEqual(k1, k3)

        with tempfile.NamedTemporaryFile() as tmp:
            self.assertTrue(ingest._is_cache_fresh(tmp.name, max_age_seconds=3600))
            old_ts = os.path.getmtime(tmp.name) - 7200
            os.utime(tmp.name, (old_ts, old_ts))
            self.assertFalse(ingest._is_cache_fresh(tmp.name, max_age_seconds=3600))

    def test_backfill_sectors_populates_missing_only(self):
        from app.data.ingest import backfill_sectors

        sectors = {"AAPL": None, "MSFT": "Information Technology", "XYZ": None}
        funds = {
            "AAPL": {"sector": "Technology"},
            "MSFT": {"sector": "Technology"},
            "XYZ": {},
        }
        out = backfill_sectors(sectors, funds)
        self.assertEqual(out["AAPL"], "Technology")
        self.assertEqual(out["MSFT"], "Information Technology")
        self.assertIsNone(out["XYZ"])

    def test_warrant_and_unit_filter(self):
        from app.universe import _is_warrant_or_unit

        # Should filter 5-letter NASDAQ warrants/units/rights
        for bad in ("ABLVW", "AACIU", "AACBR", "ACONW", "ALDFU"):
            self.assertTrue(_is_warrant_or_unit(bad), f"Expected {bad} to be filtered")

        # Must preserve real stocks
        for good in ("AAPL", "GOOGL", "BRK-B", "BF-B", "FOXA", "LOW", "NOW", "NVDA", "PLTR"):
            self.assertFalse(_is_warrant_or_unit(good), f"Expected {good} to be kept")


class TestGeminiAndStructuredSentiment(unittest.TestCase):
    def test_gemini_interactions_api_and_structured_json(self):
        from app.agents import llm
        from app.broker import news

        captured_kwargs = {}

        class FakeInteractions:
            def create(self, **kwargs):
                captured_kwargs.update(kwargs)
                return types.SimpleNamespace(output_text='{"score": 0.42}')

        class FakeClient:
            def __init__(self, api_key=None):
                self.api_key = api_key
                self.interactions = FakeInteractions()

        fake_genai = types.SimpleNamespace(Client=FakeClient)
        fake_google = types.ModuleType("google")
        fake_google.genai = fake_genai

        cfg = {"llm": {"enabled": True, "provider": "gemini", "model": "llama3", "gemini_model": "gemini-4-hydrogen"}}
        with mock.patch.dict(sys.modules, {"google": fake_google, "google.genai": fake_genai}), \
             mock.patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}):
            score = news.llm_sentiment(cfg, "NVDA", ["NVIDIA beats revenue expectations"])

        self.assertAlmostEqual(score, 0.42)
        self.assertEqual(captured_kwargs["model"], "gemini-4-hydrogen")
        self.assertFalse(captured_kwargs["store"])
        self.assertEqual(captured_kwargs["response_format"]["mime_type"], "application/json")
        self.assertIn("schema", captured_kwargs["response_format"])


class TestAlpacaModernSDK(unittest.TestCase):
    def test_alpaca_broker_uses_alpaca_py_when_available(self):
        from app.broker.alpaca import AlpacaBroker

        submitted = {}

        class FakeTradingClient:
            def __init__(self, key, secret, paper=True):
                self.paper = paper

            def get_account(self):
                return types.SimpleNamespace(cash="1000.0", equity="5000.0", buying_power="2000.0")

            def get_all_positions(self):
                return [
                    types.SimpleNamespace(
                        symbol="AAPL",
                        avg_entry_price="200.0",
                        current_price="220.0",
                        qty="5.0",
                        market_value="1100.0",
                    )
                ]

            def submit_order(self, order_data=None):
                submitted["req"] = order_data
                return types.SimpleNamespace(status="accepted", id="alp-123")

        class FakeMarketOrderRequest:
            def __init__(self, **kw):
                self.__dict__.update(kw)

        fake_client_mod = types.ModuleType("alpaca.trading.client")
        fake_client_mod.TradingClient = FakeTradingClient
        fake_req_mod = types.ModuleType("alpaca.trading.requests")
        fake_req_mod.MarketOrderRequest = FakeMarketOrderRequest
        fake_enum_mod = types.ModuleType("alpaca.trading.enums")
        fake_enum_mod.OrderSide = types.SimpleNamespace(BUY="buy", SELL="sell")
        fake_enum_mod.TimeInForce = types.SimpleNamespace(DAY="day")
        fake_trading_mod = types.ModuleType("alpaca.trading")
        fake_alpaca_mod = types.ModuleType("alpaca")

        modules = {
            "alpaca": fake_alpaca_mod,
            "alpaca.trading": fake_trading_mod,
            "alpaca.trading.client": fake_client_mod,
            "alpaca.trading.requests": fake_req_mod,
            "alpaca.trading.enums": fake_enum_mod,
        }

        broker = AlpacaBroker()
        with mock.patch.dict(sys.modules, modules):
            self.assertTrue(broker.login({"api_key": "k", "api_secret": "s", "paper": True}))
            bal = broker.get_account_balances()
            self.assertEqual(bal["equity"], 5000.0)
            self.assertEqual(bal["market_value"], 4000.0)
            pos = broker.get_positions()
            self.assertEqual(len(pos), 1)
            self.assertAlmostEqual(pos[0]["pnl_pct"], 0.10)
            ord_res = broker.place_order("AAPL", "buy", 150.0, dry_run=False)
            self.assertEqual(ord_res["id"], "alp-123")
            self.assertEqual(submitted["req"].notional, 150.0)
            self.assertEqual(broker.place_order("AAPL", "bad", 150.0, dry_run=False)["status"], "error")


class TestRealPackagesEndToEnd(unittest.TestCase):
    """End-to-end tests using real numpy/pandas/scipy/bcrypt/cryptography when installed."""

    def test_features_optimizer_and_risk_gate_end_to_end(self):
        try:
            import numpy as np
            import pandas as pd
            import scipy  # noqa: F401
        except ImportError:
            self.skipTest("numpy/pandas/scipy not installed")

        from app.features import build_feature_table, compute_daily_returns
        from app.optimizer import build_portfolio
        from app.risk import run_risk_gate

        rng = np.random.default_rng(42)
        dates = pd.bdate_range("2025-01-01", periods=300)
        tickers = [f"T{i:02d}" for i in range(24)] + ["CLONE", "CRASH", "SHORT"]
        sectors = {f"T{i:02d}": ["Tech", "Health", "Finance", "Energy", "Industrials"][i % 5] for i in range(24)}
        sectors["CLONE"] = "Tech"
        sectors["CRASH"] = "Energy"
        sectors["SHORT"] = "Health"

        close_data = {}
        for i in range(24):
            drift = 0.0005 + (i % 6) * 0.00015
            shocks = rng.normal(drift, 0.012, size=len(dates))
            close_data[f"T{i:02d}"] = 100.0 * np.exp(np.cumsum(shocks))

        # Highly correlated clone of T00 (>0.99 corr)
        close_data["CLONE"] = close_data["T00"] * (1.0 + rng.normal(0.0, 0.0002, size=len(dates)))
        # Extreme drawdown name (-80% crash)
        crash_px = np.linspace(100.0, 20.0, len(dates))
        close_data["CRASH"] = crash_px
        # Short history (<252 obs)
        short_px = np.full(len(dates), np.nan)
        short_px[-50:] = np.linspace(50.0, 60.0, 50)
        close_data["SHORT"] = short_px

        close_df = pd.DataFrame(close_data, index=dates)
        prices = pd.concat({"Close": close_df}, axis=1)

        # Include explicit None values (triggers yfinance np.isfinite(None) bug if unfixed)
        fundamentals = {
            tk: {
                "trailingPE": None if idx % 3 == 0 else 15.0 + idx,
                "priceToBook": None if idx % 4 == 0 else 2.5,
                "returnOnEquity": 0.18,
                "debtToEquity": 120.0,  # yfinance percentage (1.2x)
                "grossMargins": 0.45,
                "freeCashflow": None,
            }
            for idx, tk in enumerate(tickers)
        }

        cfg = {
            "data": {"min_history_days": 252},
            "signals": {
                "momentum_lookback_days": 252,
                "momentum_skip_days": 21,
                "volatility_lookback_days": 63,
                "value_weight": 0.30,
                "momentum_weight": 0.50,
                "quality_weight": 0.20,
            },
            "portfolio": {
                "cash_buffer_min": 0.05,
                "cash_buffer_target": 0.10,
                "max_position_weight": 0.05,
                "sector_cap": 0.25,
                "min_positions": 15,
                "max_positions": 22,
            },
            "risk": {
                "max_portfolio_vol_annual": 0.50,
                "max_single_name_vol_annual": 0.80,
                "max_drawdown_lookback_days": 252,
                "max_single_name_drawdown": 0.65,
                "correlation_cluster_threshold": 0.80,
                "allow_unclassified_sector": True,
            },
        }

        feats = build_feature_table(cfg, {"prices": prices, "fundamentals": fundamentals})
        self.assertNotIn("SHORT", feats.index)  # min_history_days enforced
        self.assertIn("T00", feats.index)

        returns = compute_daily_returns(prices)
        proposal = build_portfolio(cfg, feats, sectors, returns=returns)

        self.assertEqual(proposal["notes"]["cov_mode"], "shrunk_covariance")
        self.assertNotIn("CRASH", proposal["weights"])  # filtered by MaxDD
        # Cannot hold both T00 and its 0.99-correlated CLONE
        self.assertFalse("T00" in proposal["weights"] and "CLONE" in proposal["weights"])

        # Every position <= 5% cap and every sector <= 25% cap
        for tk, w in proposal["weights"].items():
            self.assertLessEqual(w, 0.05 + 1e-5, f"{tk} weight {w} exceeded cap")

        risk = run_risk_gate(cfg, proposal, feats, sectors, returns=returns)
        self.assertTrue(risk["pass"], f"Risk gate failed unexpectedly: {risk['fail_reasons']}")
        self.assertIsNotNone(risk["port_vol_actual"])
        self.assertLess(risk["port_vol_actual"], risk["port_vol_proxy"])
        for sec, sw in risk["sector_exposure"].items():
            self.assertLessEqual(sw, 0.25 + 1e-5, f"Sector {sec} weight {sw} exceeded cap")

        # Regression test: when n * max_w < target_invested (e.g., 16 stocks * 5% = 80% < 90%),
        # optimizer must hold extra cash (20%) instead of inflating weights above max_position_weight.
        small_feats = feats.iloc[:16]
        small_prop = build_portfolio(cfg, small_feats, sectors, returns=returns)
        for tk, w in small_prop["weights"].items():
            self.assertLessEqual(w, 0.05 + 1e-5, f"{tk} breached 5% cap with 16 candidates")
        self.assertGreaterEqual(small_prop["cash_weight"], 0.20 - 1e-5)
        small_risk = run_risk_gate(cfg, small_prop, small_feats, sectors, returns=returns)
        self.assertTrue(small_risk["pass"], f"16-stock risk gate failed: {small_risk['fail_reasons']}")

    def test_auth_db_encrypted_telegram_token_and_key_permissions(self):
        try:
            import bcrypt  # noqa: F401
            import cryptography  # noqa: F401
        except ImportError:
            self.skipTest("bcrypt/cryptography not installed")

        from app.auth import db

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_db = Path(tmpdir) / "users.db"
            tmp_key = Path(tmpdir) / ".fernet.key"
            with mock.patch.object(db, "DB_PATH", tmp_db), \
                 mock.patch.object(db, "_KEY_PATH", tmp_key):
                db.init_db()
                self.assertEqual(db.count_users(), 0)
                uid = db.create_user("admin@example.com", "Admin", "SuperSecret123")
                self.assertIsNotNone(uid)
                self.assertEqual(db.count_users(), 1)
                self.assertIsNotNone(db.authenticate("admin@example.com", "SuperSecret123"))
                self.assertIsNone(db.authenticate("admin@example.com", "wrong"))

                # Save telegram token -> must be encrypted in SQLite, decrypted via get_settings
                db.save_settings(uid, telegram_token="12345:SECRET_BOT_TOKEN", profit_target=0.15)
                with db.get_conn() as conn:
                    raw = conn.execute(
                        "SELECT telegram_token FROM user_settings WHERE user_id=?", (uid,)
                    ).fetchone()["telegram_token"]
                self.assertTrue(raw.startswith("enc:"))
                self.assertNotIn("SECRET_BOT_TOKEN", raw)

                settings = db.get_settings(uid)
                self.assertEqual(settings["telegram_token"], "12345:SECRET_BOT_TOKEN")
                self.assertAlmostEqual(settings["profit_target"], 0.15)

                # Key file created with 0o600 permissions
                mode = os.stat(tmp_key).st_mode & 0o777
                self.assertEqual(mode, 0o600)


if __name__ == "__main__":
    unittest.main()
