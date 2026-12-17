"""Spoločné rozhranie pre brokerov.

Bot pracuje s "uncami" zlata (oz). Adaptér prevedie unce na objem brokera (lot, units)
podľa veľkosti kontraktu a zaokrúhli na povolený krok.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


class BrokerError(RuntimeError):
    pass


class NotDemoAccountError(BrokerError):
    """Účet nie je demo – bot naň odmietne posielať príkazy."""


@dataclass
class AccountInfo:
    account_id: str
    name: str
    currency: str
    equity: float
    balance: float
    is_demo: bool
    extra: dict


@dataclass
class Position:
    units_oz: float      # kladné = long, záporné = short (v unciach)
    avg_price: float
    volume: float        # v jednotkách brokera (lot / units), so znamienkom
    unrealized_pnl: float


class Broker(ABC):
    name: str = "broker"
    symbol: str = ""

    @abstractmethod
    def connect(self) -> AccountInfo:
        """Pripojí sa a overí, že ide o DEMO účet (inak NotDemoAccountError)."""

    @abstractmethod
    def account(self) -> AccountInfo: ...

    @abstractmethod
    def quote(self) -> tuple[float, float]:
        """(bid, ask)"""

    @abstractmethod
    def position(self) -> Position: ...

    @abstractmethod
    def set_position(self, target_oz: float, comment: str = "") -> dict | None:
        """Upraví pozíciu na cieľový počet uncí (záporné = short). Vráti info o obchode alebo None."""

    @abstractmethod
    def oz_per_volume_unit(self) -> float:
        """Koľko uncí zodpovedá 1 jednotke objemu brokera."""

    def describe(self) -> dict:
        acc = self.account()
        pos = self.position()
        bid, ask = self.quote()
        return {"broker": self.name, "symbol": self.symbol, "account": acc.__dict__, "position": pos.__dict__,
                "bid": bid, "ask": ask, "oz_per_volume_unit": self.oz_per_volume_unit()}
