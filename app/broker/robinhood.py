"""
AstraQuant – Robinhood broker client
Wraps robin_stocks for login, account info, positions, and order execution.
"""
from __future__ import annotations

from datetime import datetime, timezone

try:
    import robin_stocks.robinhood as rh
    AVAILABLE = True
except ImportError:
    AVAILABLE = False


def _check():
    if not AVAILABLE:
        raise ImportError("robin-stocks not installed. Run: pip install robin-stocks")


# ── Auth ──────────────────────────────────────────────────────────────────────

def login(username: str, password: str, mfa_code: str | None = None) -> bool:
    _check()
    try:
        rh.login(
            username=username,
            password=password,
            expiresIn=86400 * 7,   # 7-day session token
            store_session=True,    # caches token in ~/.tokens/ so MFA not needed every run
            mfa_code=mfa_code,
        )
        return True
    except Exception as e:
        print(f"  [RH] login error: {e}")
        return False


def logout():
    if not AVAILABLE:
        return
    try:
        rh.logout()
    except Exception:
        pass


# ── Account ───────────────────────────────────────────────────────────────────

def get_account_balances() -> dict:
    """
    Return accurate cash and equity figures.
    Uses 'cash' (not 'buying_power') because buying_power includes margin credit
    on margin accounts — cash is the actual spendable money you own.
    """
    _check()
    try:
        acct = rh.profiles.load_account_profile()
        port = rh.profiles.load_portfolio_profile()
        cash  = float(acct.get("cash") or acct.get("portfolio_cash") or 0)
        equity = float(port.get("equity") or 0)
        market_value = float(port.get("market_value") or 0)
        return {
            "cash": cash,               # real spendable cash (matches Robinhood app)
            "equity": equity,           # total account value (cash + stocks)
            "market_value": market_value,  # current value of open stock positions
            "margin_buying_power": float(acct.get("buying_power") or 0),  # includes margin (do not use for sizing)
        }
    except Exception as e:
        print(f"  [RH] balances error: {e}")
        return {"cash": 0.0, "equity": 0.0, "market_value": 0.0, "margin_buying_power": 0.0}


def get_buying_power() -> float:
    """Real cash available — does NOT include margin credit."""
    return get_account_balances()["cash"]


def get_portfolio_value() -> float:
    """Total account equity (cash + stocks)."""
    return get_account_balances()["equity"]


# ── Positions ─────────────────────────────────────────────────────────────────

def get_positions() -> list[dict]:
    """
    Return enriched open positions.
    Each item: {symbol, quantity, avg_cost, current_price, market_value, pnl_pct}
    """
    _check()
    try:
        raw = rh.get_open_stock_positions() or []
        positions = []
        symbols = []

        for p in raw:
            sym = rh.get_symbol_by_url(p.get("instrument")) if p.get("instrument") else None
            if not sym:
                continue
            symbols.append(sym)
            positions.append({
                "symbol": sym,
                "quantity": float(p.get("quantity") or 0),
                "avg_cost": float(p.get("average_buy_price") or 0),
                "current_price": 0.0,
                "market_value": 0.0,
                "pnl_pct": 0.0,
            })

        if symbols:
            prices = rh.get_latest_price(symbols, priceType="ask_price", includeExtendedHours=False)
            for pos, price_str in zip(positions, prices):
                if price_str:
                    price = float(price_str)
                    pos["current_price"] = price
                    pos["market_value"] = pos["quantity"] * price
                    if pos["avg_cost"] > 0:
                        pos["pnl_pct"] = (price - pos["avg_cost"]) / pos["avg_cost"]

        return positions
    except Exception as e:
        print(f"  [RH] get_positions error: {e}")
        return []


# ── Orders ────────────────────────────────────────────────────────────────────

def buy_fractional(symbol: str, dollars: float, dry_run: bool = True) -> dict:
    """Buy $dollars of symbol as a fractional-share market order."""
    _check()
    if dry_run:
        return {"status": "DRY_RUN", "symbol": symbol, "dollars": dollars,
                "timestamp_utc": datetime.now(timezone.utc).isoformat()}
    try:
        order = rh.order_buy_fractional_by_price(symbol, dollars, timeInForce="gfd")
        return {
            "status": "submitted",
            "symbol": symbol,
            "dollars": dollars,
            "order_id": (order or {}).get("id"),
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        }
    except Exception as e:
        return {"status": "error", "symbol": symbol, "error": str(e)}


def sell_position(symbol: str, quantity: float, dry_run: bool = True) -> dict:
    """Sell the full quantity of symbol as a fractional-share market order."""
    _check()
    if dry_run:
        return {"status": "DRY_RUN", "symbol": symbol, "quantity": quantity,
                "timestamp_utc": datetime.now(timezone.utc).isoformat()}
    try:
        order = rh.order_sell_fractional_shares_by_quantity(symbol, quantity, timeInForce="gfd")
        return {
            "status": "submitted",
            "symbol": symbol,
            "quantity": quantity,
            "order_id": (order or {}).get("id"),
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        }
    except Exception as e:
        return {"status": "error", "symbol": symbol, "error": str(e)}
