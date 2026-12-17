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
        acct = rh.profiles.load_account_profile() or {}
        port = rh.profiles.load_portfolio_profile() or {}
        raw_cash = acct.get("cash")
        if raw_cash is None:
            raw_cash = acct.get("portfolio_cash") or 0
        cash_held = float(acct.get("cash_held_for_orders") or 0)
        # Strictly spendable non-margin cash (never negative, excludes cash reserved for open orders)
        cash = max(0.0, float(raw_cash) - cash_held)
        equity = float(port.get("equity") or 0)
        market_value = float(port.get("market_value") or 0)
        return {
            "cash": cash,               # real spendable cash (no margin, excludes pending orders)
            "equity": equity,           # total account value (cash + stocks)
            "market_value": market_value,  # current value of open stock positions
            "margin_buying_power": float(acct.get("buying_power") or 0),  # includes margin (NEVER use)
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
            prices = rh.get_latest_price(symbols, priceType="bid_price", includeExtendedHours=False) or []
            fallback_prices = None
            for idx, pos in enumerate(positions):
                price_str = prices[idx] if idx < len(prices) else None
                if not price_str:
                    if fallback_prices is None:
                        fallback_prices = rh.get_latest_price(symbols, includeExtendedHours=False) or []
                    price_str = fallback_prices[idx] if idx < len(fallback_prices) else None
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

def _parse_order_response(order, symbol: str, **extra) -> dict:
    """Validate a robin_stocks order response; detect silent API errors."""
    if not isinstance(order, dict):
        return {
            "status": "error",
            "symbol": symbol,
            "error": f"Empty or invalid broker response: {order!r}",
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            **extra,
        }

    # robin_stocks returns error dicts (e.g. {'detail': ...}) without raising
    err_detail = (
        order.get("detail")
        or order.get("non_field_errors")
        or order.get("reject_reason")
        or order.get("error")
    )
    order_id = order.get("id")
    if err_detail or not order_id:
        err_msg = str(err_detail) if err_detail else f"Missing order id in response: {order}"
        return {
            "status": "error",
            "symbol": symbol,
            "error": err_msg,
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            **extra,
        }

    state = str(order.get("state") or "submitted").lower()
    if state in ("rejected", "failed", "cancelled", "canceled"):
        return {
            "status": "rejected" if state == "rejected" else "error",
            "symbol": symbol,
            "order_id": order_id,
            "error": f"Order state: {state}",
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            **extra,
        }

    return {
        "status": "submitted",
        "symbol": symbol,
        "order_id": order_id,
        "state": state,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        **extra,
    }


def buy_fractional(symbol: str, dollars: float, dry_run: bool = True) -> dict:
    """Buy $dollars of symbol as a fractional-share market order."""
    _check()
    amount = round(float(dollars), 2)
    if dry_run:
        return {"status": "DRY_RUN", "symbol": symbol, "dollars": amount,
                "timestamp_utc": datetime.now(timezone.utc).isoformat()}
    try:
        order = rh.order_buy_fractional_by_price(symbol, amount, timeInForce="gfd")
        return _parse_order_response(order, symbol, dollars=amount)
    except Exception as e:
        return {"status": "error", "symbol": symbol, "dollars": amount, "error": str(e)}


def sell_fractional_by_price(symbol: str, dollars: float, dry_run: bool = True) -> dict:
    """Sell $dollars worth of symbol as a fractional-share market order."""
    _check()
    amount = round(float(dollars), 2)
    if dry_run:
        return {"status": "DRY_RUN", "symbol": symbol, "dollars": amount,
                "timestamp_utc": datetime.now(timezone.utc).isoformat()}
    try:
        order = rh.order_sell_fractional_by_price(symbol, amount, timeInForce="gfd")
        return _parse_order_response(order, symbol, dollars=amount)
    except Exception as e:
        return {"status": "error", "symbol": symbol, "dollars": amount, "error": str(e)}


def sell_position(symbol: str, quantity: float, dry_run: bool = True) -> dict:
    """Sell the full quantity of symbol as a fractional-share market order."""
    _check()
    qty = float(quantity)
    if dry_run:
        return {"status": "DRY_RUN", "symbol": symbol, "quantity": qty,
                "timestamp_utc": datetime.now(timezone.utc).isoformat()}
    try:
        order = rh.order_sell_fractional_shares_by_quantity(symbol, qty, timeInForce="gfd")
        return _parse_order_response(order, symbol, quantity=qty)
    except Exception as e:
        return {"status": "error", "symbol": symbol, "quantity": qty, "error": str(e)}
