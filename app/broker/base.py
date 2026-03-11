"""
AstraQuant – Broker abstraction base class.
All broker implementations must implement this interface.
"""
from __future__ import annotations
from abc import ABC, abstractmethod


class BrokerBase(ABC):

    @abstractmethod
    def login(self, creds: dict) -> bool:
        """Authenticate with the broker. Returns True on success."""

    @abstractmethod
    def logout(self): ...

    @abstractmethod
    def get_account_balances(self) -> dict:
        """Return dict with keys: cash, market_value, equity, margin_buying_power"""

    @abstractmethod
    def get_positions(self) -> list[dict]:
        """Return list of position dicts with keys:
           symbol, quantity, avg_cost, current_price, market_value, pnl_pct
        """

    @abstractmethod
    def place_order(self, symbol: str, side: str, dollars: float, dry_run: bool = True) -> dict:
        """Place a fractional market order.
           side: 'buy' | 'sell'
           Returns order result dict.
        """

    # ── Broker metadata ───────────────────────────────────────────────────────

    @classmethod
    def name(cls) -> str:
        return cls.__name__.replace("Broker", "")

    @classmethod
    def required_fields(cls) -> list[dict]:
        """Return list of credential field definitions for the UI.
           Each dict: {key, label, type ('text'|'password'), help}
        """
        return []
