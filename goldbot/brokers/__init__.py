"""Napojenie na brokerov. Všetky adaptéry obchodujú IBA na demo účtoch – reálny účet odmietnu."""
from __future__ import annotations

from .base import Broker, BrokerError, NotDemoAccountError


def get_broker(name: str) -> Broker | None:
    """Vráti adaptér podľa názvu. "local" = vstavaný simulátor (None)."""
    if name in (None, "", "local"):
        return None
    if name == "rstockstrader":
        from .rstockstrader import RStocksTraderBroker
        return RStocksTraderBroker.from_env()
    if name == "mt5":
        from .mt5 import MT5Broker
        return MT5Broker.from_env()
    raise BrokerError(f"Neznámy broker: {name}")


BROKERS = {
    "local": "Lokálny simulátor (bez brokera)",
    "rstockstrader": "RoboForex – R StocksTrader (REST API, demo účet)",
    "mt5": "RoboForex – MetaTrader 5 (demo účet, iba Windows)",
}

__all__ = ["Broker", "BrokerError", "NotDemoAccountError", "get_broker", "BROKERS"]
