"""
AstraQuant – Robinhood broker implementing BrokerBase.
Wraps the existing robinhood.py module.
"""
from __future__ import annotations
from app.broker.base import BrokerBase
from app.broker import robinhood as rh


class RobinhoodBroker(BrokerBase):

    @classmethod
    def required_fields(cls) -> list[dict]:
        return [
            {"key": "username", "label": "Email",    "type": "text",     "help": "Your Robinhood login email"},
            {"key": "password", "label": "Password", "type": "password", "help": "Your Robinhood password"},
        ]

    def login(self, creds: dict) -> bool:
        return rh.login(creds["username"], creds["password"])

    def logout(self):
        rh.logout()

    def get_account_balances(self) -> dict:
        return rh.get_account_balances()

    def get_positions(self) -> list[dict]:
        return rh.get_positions()

    def place_order(self, symbol: str, side: str, dollars: float, dry_run: bool = True) -> dict:
        side_norm = (side or "").lower().strip()
        if side_norm not in ("buy", "sell"):
            return {"status": "error", "symbol": symbol, "error": f"Invalid order side: {side!r}"}
        if dry_run:
            return {"status": "paper_simulated", "symbol": symbol, "side": side_norm, "dollars": round(float(dollars), 2)}
        if side_norm == "buy":
            return rh.buy_fractional(symbol, dollars, dry_run=False)
        return rh.sell_fractional_by_price(symbol, dollars, dry_run=False)
