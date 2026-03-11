"""
AstraQuant – Alpaca broker implementation.
Supports both live and paper trading via Alpaca's API.
Free paper trading account: https://app.alpaca.markets
"""
from __future__ import annotations
from app.broker.base import BrokerBase


class AlpacaBroker(BrokerBase):

    def __init__(self):
        self._api = None

    @classmethod
    def required_fields(cls) -> list[dict]:
        return [
            {"key": "api_key",    "label": "API Key",        "type": "text",     "help": "Found in Alpaca dashboard → API Keys"},
            {"key": "api_secret", "label": "API Secret",     "type": "password", "help": "Shown once when you create the key"},
            {"key": "paper",      "label": "Paper Trading?", "type": "checkbox", "help": "Use Alpaca paper account (free, no real money)"},
        ]

    def login(self, creds: dict) -> bool:
        try:
            import alpaca_trade_api as tradeapi
            base_url = (
                "https://paper-api.alpaca.markets"
                if creds.get("paper", True)
                else "https://api.alpaca.markets"
            )
            self._api = tradeapi.REST(
                creds["api_key"], creds["api_secret"], base_url=base_url, api_version="v2"
            )
            self._api.get_account()   # validate credentials
            return True
        except Exception:
            return False

    def logout(self):
        self._api = None

    def get_account_balances(self) -> dict:
        acct = self._api.get_account()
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
        positions = []
        for p in self._api.list_positions():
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
        if dry_run:
            return {"status": "paper_simulated", "symbol": symbol, "side": side, "dollars": dollars}
        try:
            order = self._api.submit_order(
                symbol=symbol,
                notional=round(dollars, 2),
                side=side,
                type="market",
                time_in_force="day",
            )
            return {"status": order.status, "id": order.id, "symbol": symbol}
        except Exception as e:
            return {"status": "error", "error": str(e)}
