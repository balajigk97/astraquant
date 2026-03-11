"""
AstraQuant – Broker registry
Maps broker name → class and credential field definitions.
Add new brokers here.
"""
from __future__ import annotations

BROKERS: dict[str, dict] = {
    "robinhood": {
        "label": "Robinhood",
        "logo": "🏹",
        "class": "app.broker.robinhood_broker.RobinhoodBroker",
        "fields": [
            {"key": "username", "label": "Email",    "type": "text",     "help": "Your Robinhood login email"},
            {"key": "password", "label": "Password", "type": "password", "help": "Your Robinhood password"},
        ],
        "notes": "Robinhood does not provide an official API. Uses robin-stocks library.",
    },
    "alpaca": {
        "label": "Alpaca",
        "logo": "🦙",
        "class": "app.broker.alpaca.AlpacaBroker",
        "fields": [
            {"key": "api_key",    "label": "API Key",        "type": "text",     "help": "Alpaca dashboard → API Keys"},
            {"key": "api_secret", "label": "API Secret",     "type": "password", "help": "Shown once at key creation"},
            {"key": "paper",      "label": "Paper Trading?", "type": "checkbox", "help": "Use paper account (no real money)"},
        ],
        "notes": "Free paper trading available. Live trading requires funded account.",
    },
    "ibkr": {
        "label": "Interactive Brokers",
        "logo": "🏦",
        "class": None,   # coming soon
        "fields": [],
        "notes": "Coming soon.",
    },
    "schwab": {
        "label": "Charles Schwab / TD Ameritrade",
        "logo": "📈",
        "class": None,
        "fields": [],
        "notes": "Coming soon.",
    },
}


def get_broker_instance(broker_key: str):
    """Instantiate and return a broker object, or None if not yet supported."""
    info = BROKERS.get(broker_key)
    if not info or not info["class"]:
        return None
    module_path, class_name = info["class"].rsplit(".", 1)
    import importlib
    mod = importlib.import_module(module_path)
    return getattr(mod, class_name)()
