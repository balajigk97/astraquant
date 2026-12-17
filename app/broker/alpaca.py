"""
AstraQuant – Alpaca broker implementation.
Supports both live and paper trading via Alpaca's official `alpaca-py` SDK
(with fallback to legacy `alpaca-trade-api` if installed).
Free paper trading account: https://app.alpaca.markets
"""
from __future__ import annotations
from app.broker.base import BrokerBase


class AlpacaBroker(BrokerBase):

    def __init__(self):
        self._client = None
        self._sdk: str | None = None

    @classmethod
    def required_fields(cls) -> list[dict]:
        return [
            {"key": "api_key",    "label": "API Key",        "type": "text",     "help": "Found in Alpaca dashboard → API Keys"},
            {"key": "api_secret", "label": "API Secret",     "type": "password", "help": "Shown once when you create the key"},
            {"key": "paper",      "label": "Paper Trading?", "type": "checkbox", "help": "Use Alpaca paper account (free, no real money)"},
        ]

    def login(self, creds: dict) -> bool:
        api_key = (creds.get("api_key") or "").strip()
        api_secret = (creds.get("api_secret") or "").strip()
        paper = bool(creds.get("paper", True))
        if not api_key or not api_secret:
            return False

        # Prefer official alpaca-py SDK
        try:
            from alpaca.trading.client import TradingClient
            client = TradingClient(api_key, api_secret, paper=paper)
            client.get_account()
            self._client = client
            self._sdk = "alpaca-py"
            return True
        except ImportError:
            pass
        except Exception as e:
            print(f"  [ALPACA] alpaca-py login error: {e}")
            return False

        # Fallback to legacy alpaca-trade-api
        try:
            import alpaca_trade_api as tradeapi
            base_url = (
                "https://paper-api.alpaca.markets"
                if paper
                else "https://api.alpaca.markets"
            )
            client = tradeapi.REST(api_key, api_secret, base_url=base_url, api_version="v2")
            client.get_account()
            self._client = client
            self._sdk = "legacy"
            return True
        except ImportError:
            print("  [ALPACA] Neither alpaca-py nor alpaca-trade-api is installed. Run: pip install alpaca-py")
            return False
        except Exception as e:
            print(f"  [ALPACA] login error: {e}")
            return False

    def logout(self):
        self._client = None
        self._sdk = None

    def get_account_balances(self) -> dict:
        acct = self._client.get_account()
        cash = float(acct.cash)
        equity = float(acct.equity)
        market_value = equity - cash
        return {
            "cash": cash,
            "market_value": market_value,
            "equity": equity,
            "margin_buying_power": float(acct.buying_power),
        }

    def get_positions(self) -> list[dict]:
        raw = (
            self._client.get_all_positions()
            if self._sdk == "alpaca-py"
            else self._client.list_positions()
        )
        positions = []
        for p in raw:
            avg_cost = float(p.avg_entry_price)
            price    = float(p.current_price)
            qty      = float(p.qty)
            mv       = float(p.market_value)
            pnl_pct  = (price - avg_cost) / avg_cost if avg_cost else 0.0
            positions.append({
                "symbol":        p.symbol,
                "quantity":      qty,
                "avg_cost":      avg_cost,
                "current_price": price,
                "market_value":  mv,
                "pnl_pct":       pnl_pct,
            })
        return positions

    def place_order(self, symbol: str, side: str, dollars: float, dry_run: bool = True) -> dict:
        side_norm = (side or "").lower().strip()
        if side_norm not in ("buy", "sell"):
            return {"status": "error", "symbol": symbol, "error": f"Invalid order side: {side!r}"}
        amount = round(float(dollars), 2)
        if dry_run:
            return {"status": "paper_simulated", "symbol": symbol, "side": side_norm, "dollars": amount}
        try:
            if self._sdk == "alpaca-py":
                from alpaca.trading.requests import MarketOrderRequest
                from alpaca.trading.enums import OrderSide, TimeInForce
                req = MarketOrderRequest(
                    symbol=symbol,
                    notional=amount,
                    side=OrderSide.BUY if side_norm == "buy" else OrderSide.SELL,
                    time_in_force=TimeInForce.DAY,
                )
                order = self._client.submit_order(order_data=req)
                return {"status": str(order.status), "id": str(order.id), "symbol": symbol}
            order = self._client.submit_order(
                symbol=symbol,
                notional=amount,
                side=side_norm,
                type="market",
                time_in_force="day",
            )
            return {"status": str(order.status), "id": str(order.id), "symbol": symbol}
        except Exception as e:
            return {"status": "error", "symbol": symbol, "error": str(e)}
