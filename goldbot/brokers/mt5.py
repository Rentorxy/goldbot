"""RoboForex – MetaTrader 5 cez oficiálny balík `MetaTrader5` (iba Windows, terminál MT5 musí bežať).

Nastavenie (.env):
  MT5_LOGIN=12345678
  MT5_PASSWORD=...
  MT5_SERVER=RoboForex-Demo         (presný názov servera nájdete v MT5 pri prihlásení)
  MT5_SYMBOL=XAUUSD
  MT5_PATH=C:\\Program Files\\RoboForex MT5 Terminal\\terminal64.exe   (voliteľné)
"""
from __future__ import annotations

import math
import os

from .base import AccountInfo, Broker, BrokerError, NotDemoAccountError, Position

MAGIC = 4242001


class MT5Broker(Broker):
    name = "mt5"

    def __init__(self, login: int | None, password: str, server: str, symbol: str = "XAUUSD", path: str | None = None):
        try:
            import MetaTrader5 as mt5  # noqa: N813
        except ImportError as e:
            raise BrokerError("Chýba balík MetaTrader5 (pip install MetaTrader5). Funguje iba na Windows.") from e
        self.mt5 = mt5
        self.login, self.password, self.server, self.path = login, password, server, path
        self.symbol = symbol
        self._connected = False

    @classmethod
    def from_env(cls) -> "MT5Broker":
        login = os.getenv("MT5_LOGIN")
        return cls(int(login) if login else None, os.getenv("MT5_PASSWORD", ""), os.getenv("MT5_SERVER", ""),
                   os.getenv("MT5_SYMBOL", "XAUUSD"), os.getenv("MT5_PATH") or None)

    def _err(self, what: str) -> BrokerError:
        return BrokerError(f"MT5: {what} – {self.mt5.last_error()}")

    def connect(self) -> AccountInfo:
        mt5 = self.mt5
        kw = {}
        if self.path:
            kw["path"] = self.path
        if self.login:
            kw.update(login=self.login, password=self.password, server=self.server)
        if not mt5.initialize(**kw):
            raise self._err("nepodarilo sa pripojiť k terminálu")
        info = mt5.account_info()
        if info is None:
            raise self._err("nie je prihlásený účet")
        if info.trade_mode != mt5.ACCOUNT_TRADE_MODE_DEMO:
            mt5.shutdown()
            raise NotDemoAccountError(f"Účet {info.login} nie je DEMO. Bot ho odmieta použiť.")
        if not mt5.symbol_select(self.symbol, True):
            raise self._err(f"symbol {self.symbol} nie je dostupný")
        self._connected = True
        return self.account()

    def _ensure(self):
        if not self._connected:
            self.connect()

    def account(self) -> AccountInfo:
        self._ensure()
        i = self.mt5.account_info()
        return AccountInfo(str(i.login), i.name, i.currency, float(i.equity), float(i.balance),
                           i.trade_mode == self.mt5.ACCOUNT_TRADE_MODE_DEMO,
                           {"server": i.server, "leverage": i.leverage,
                            "hedging": i.margin_mode == self.mt5.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING})

    def _sym(self):
        s = self.mt5.symbol_info(self.symbol)
        if s is None:
            raise self._err(f"symbol {self.symbol}")
        return s

    def oz_per_volume_unit(self) -> float:
        self._ensure()
        return float(self._sym().trade_contract_size or 100.0)

    def quote(self) -> tuple[float, float]:
        self._ensure()
        t = self.mt5.symbol_info_tick(self.symbol)
        if t is None:
            raise self._err("žiadna cena")
        return float(t.bid), float(t.ask)

    def _positions(self):
        return [p for p in (self.mt5.positions_get(symbol=self.symbol) or []) if p.magic == MAGIC]

    def position(self) -> Position:
        self._ensure()
        ps = self._positions()
        vol = sum(p.volume * (1 if p.type == self.mt5.POSITION_TYPE_BUY else -1) for p in ps)
        gross = sum(p.volume for p in ps)
        avg = sum(p.volume * p.price_open for p in ps) / gross if gross else 0.0
        return Position(vol * self.oz_per_volume_unit(), avg, vol, sum(p.profit for p in ps))

    def _filling(self, s) -> int:
        mt5 = self.mt5
        if s.filling_mode & 1:
            return mt5.ORDER_FILLING_FOK
        if s.filling_mode & 2:
            return mt5.ORDER_FILLING_IOC
        return mt5.ORDER_FILLING_RETURN

    def _send(self, side_buy: bool, volume: float, comment: str, position_ticket: int | None = None) -> dict:
        mt5 = self.mt5
        s = self._sym()
        tick = mt5.symbol_info_tick(self.symbol)
        req = {"action": mt5.TRADE_ACTION_DEAL, "symbol": self.symbol, "volume": float(volume),
               "type": mt5.ORDER_TYPE_BUY if side_buy else mt5.ORDER_TYPE_SELL,
               "price": tick.ask if side_buy else tick.bid, "deviation": 30, "magic": MAGIC,
               "comment": comment[:28], "type_time": mt5.ORDER_TIME_GTC, "type_filling": self._filling(s)}
        if position_ticket:
            req["position"] = position_ticket
        res = mt5.order_send(req)
        if res is None or res.retcode != mt5.TRADE_RETCODE_DONE:
            raise BrokerError(f"MT5 príkaz zlyhal: {getattr(res, 'retcode', None)} {getattr(res, 'comment', mt5.last_error())}")
        return {"order": res.order, "deal": res.deal, "price": res.price, "volume": res.volume,
                "side": "buy" if side_buy else "sell"}

    def close_all(self) -> list[dict]:
        self._ensure()
        return [self._send(p.type != self.mt5.POSITION_TYPE_BUY, p.volume, "goldbot close", p.ticket)
                for p in self._positions()]

    def set_position(self, target_oz: float, comment: str = "") -> dict | None:
        self._ensure()
        s = self._sym()
        step, mn, mx = s.volume_step, s.volume_min, s.volume_max
        cur = self.position()
        tv = math.floor(abs(target_oz) / self.oz_per_volume_unit() / step + 1e-9) * step
        tv = 0.0 if tv < mn else math.copysign(min(tv, mx), target_oz)
        if abs(tv - cur.volume) < 1e-9:
            return None
        out: dict = {"closed": [], "orders": [], "previous_volume": cur.volume, "target_volume": tv}
        base = cur.volume
        if cur.volume != 0 and (tv == 0 or (cur.volume > 0) != (tv > 0) or abs(tv) < abs(cur.volume)):
            out["closed"] = self.close_all()
            base = 0.0
        delta = round(abs(tv - base) / step) * step
        if delta >= mn:
            out["orders"].append(self._send(tv - base > 0, round(delta, 8), comment or "goldbot"))
        return out
