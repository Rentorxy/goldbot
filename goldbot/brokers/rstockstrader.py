"""RoboForex – R StocksTrader REST API.

Dokumentácia: https://api-doc.stockstrader.com/  (server https://api.stockstrader.com/)
Token: webový terminál R StocksTrader → Settings → API integration.

Nastavenie (.env):
  RSTOCKSTRADER_TOKEN=...          API token
  RSTOCKSTRADER_ACCOUNT_ID=...     ID demo účtu (prázdne = prvý demo účet)
  RSTOCKSTRADER_TICKER=XAUUSD      ticker zlata v R StocksTrader (overte cez „Hľadať nástroj“ v UI)
"""
from __future__ import annotations

import math
import os
import time

import httpx

from .base import AccountInfo, Broker, BrokerError, NotDemoAccountError, Position

BASE_URL = os.getenv("RSTOCKSTRADER_BASE_URL", "https://api.stockstrader.com/api/v1")
MIN_INTERVAL = 0.55  # API: max 1 požiadavka / 0,5 s na stav účtu


class RStocksTraderBroker(Broker):
    name = "rstockstrader"

    def __init__(self, token: str, account_id: str | None = None, ticker: str = "XAUUSD",
                 base_url: str = BASE_URL, client: httpx.Client | None = None):
        if not token:
            raise BrokerError("Chýba API token R StocksTrader. Vložte ho v záložke Nastavenia (token nájdete v termináli R StocksTrader → Settings → API integration).")
        self.symbol = ticker
        self.account_id = account_id or None
        self._http = client or httpx.Client(base_url=base_url, timeout=20.0)
        self._headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        self._last_call = 0.0
        self._instrument: dict | None = None
        self._system = "netting"
        self._acc_meta: dict = {}

    @classmethod
    def from_env(cls) -> "RStocksTraderBroker":
        return cls(os.getenv("RSTOCKSTRADER_TOKEN", ""), os.getenv("RSTOCKSTRADER_ACCOUNT_ID") or None,
                   os.getenv("RSTOCKSTRADER_TICKER", "XAUUSD"))

    # ---------------------------------------------------------------- HTTP
    def _req(self, method: str, path: str, data: dict | None = None, params: dict | None = None):
        wait = MIN_INTERVAL - (time.monotonic() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        try:
            r = self._http.request(method, path, headers=self._headers, data=data, params=params)
        except httpx.HTTPError as e:
            raise BrokerError(f"R StocksTrader: chyba spojenia ({e})") from e
        finally:
            self._last_call = time.monotonic()
        try:
            body = r.json()
        except ValueError:
            body = {"msg": r.text[:300]}
        if r.status_code == 401:
            raise BrokerError("R StocksTrader: neplatný alebo zrušený token (401). Vygenerujte nový v termináli.")
        if r.status_code >= 400 or body.get("code") not in (None, "ok"):
            raise BrokerError(f"R StocksTrader chyba {r.status_code}: {body.get('code', '')} {body.get('msg', '')}".strip())
        return body.get("data")

    # ---------------------------------------------------------------- účet
    def connect(self) -> AccountInfo:
        accounts = self._req("GET", "/accounts") or []
        if not accounts:
            raise BrokerError("R StocksTrader: k tokenu nie je priradený žiadny účet.")
        if self.account_id:
            acc = next((a for a in accounts if str(a.get("id")) == str(self.account_id)), None)
            if acc is None:
                raise BrokerError(f"Účet {self.account_id} sa nenašiel. Dostupné: {[a.get('id') for a in accounts]}")
        else:
            acc = next((a for a in accounts if str(a.get("type", "")).lower() == "demo"), None)
            if acc is None:
                raise NotDemoAccountError("Nenašiel sa žiadny DEMO účet. Bot obchoduje iba na demo účtoch.")
        if str(acc.get("type", "")).lower() != "demo":
            raise NotDemoAccountError(f"Účet {acc.get('id')} je typu '{acc.get('type')}', nie demo. Bot ho odmieta použiť.")
        if str(acc.get("status", "enabled")).lower() != "enabled":
            raise BrokerError(f"Účet {acc.get('id')} nie je aktívny ({acc.get('status')}).")
        self.account_id = str(acc["id"])
        self._acc_meta = acc
        self._system = str(acc.get("system", "netting")).lower()
        self._load_instrument()
        return self.account()

    def _ensure(self):
        if not self.account_id or not self._acc_meta:
            self.connect()

    def account(self) -> AccountInfo:
        self._ensure()
        st = self._req("GET", f"/accounts/{self.account_id}") or {}
        m = st.get("margin") or {}
        c = st.get("cash") or {}
        equity = m.get("equity", c.get("my_portfolio", 0.0))
        balance = m.get("balance", c.get("available_to_invest", 0.0))
        return AccountInfo(self.account_id, self._acc_meta.get("name", ""), self._acc_meta.get("currency", "USD"),
                           float(equity or 0), float(balance or 0), True,
                           {"system": self._system, "state": st})

    # ---------------------------------------------------------------- nástroj
    def _load_instrument(self):
        items = self._req("GET", f"/accounts/{self.account_id}/instruments") or []
        inst = next((i for i in items if str(i.get("ticker", "")).upper() == self.symbol.upper()), None)
        if inst is None:
            hits = [i.get("ticker") for i in items if "XAU" in str(i.get("ticker", "")).upper()
                    or "GOLD" in str(i.get("description", "")).upper()][:10]
            raise BrokerError(f"Ticker '{self.symbol}' sa na účte nenašiel. Kandidáti na zlato: {hits or 'žiadni'}. "
                              "Nastavte RSTOCKSTRADER_TICKER.")
        if str(inst.get("trade_mode", "full")).lower() not in ("full", "long_only", "longonly"):
            raise BrokerError(f"Nástroj {self.symbol} sa teraz nedá obchodovať (trade_mode={inst.get('trade_mode')}).")
        self._instrument = inst

    def search_instruments(self, query: str = "XAU") -> list[dict]:
        self._ensure()
        items = self._req("GET", f"/accounts/{self.account_id}/instruments") or []
        q = query.upper()
        return [i for i in items if q in str(i.get("ticker", "")).upper() or q in str(i.get("description", "")).upper()][:50]

    def oz_per_volume_unit(self) -> float:
        self._ensure()
        return float((self._instrument or {}).get("contract_size") or 1.0)

    def _round_volume(self, vol: float) -> float:
        inst = self._instrument or {}
        step = float(inst.get("volume_step") or 0.01)
        mn = float(inst.get("min_volume") or step)
        mx = float(inst.get("max_volume") or 1e12)
        v = math.floor(abs(vol) / step + 1e-9) * step
        if v < mn:
            return 0.0
        return round(min(v, mx), 8)

    def quote(self) -> tuple[float, float]:
        self._ensure()
        q = self._req("GET", f"/accounts/{self.account_id}/instruments/{self.symbol}/quote") or {}
        bid, ask = q.get("bid_price"), q.get("ask_price")
        if not bid or not ask:
            last = q.get("last_price")
            if not last:
                raise BrokerError(f"Pre {self.symbol} nie je dostupná cena (trh zatvorený?).")
            bid = ask = last
        return float(bid), float(ask)

    # ---------------------------------------------------------------- pozícia
    def _open_deals(self) -> list[dict]:
        deals = self._req("GET", f"/accounts/{self.account_id}/deals", params={"limit": 500}) or []
        return [d for d in deals if str(d.get("ticker", "")).upper() == self.symbol.upper()
                and str(d.get("status", "open")).lower() != "closed"]

    def position(self) -> Position:
        self._ensure()
        deals = self._open_deals()
        vol = sum(float(d["volume"]) * (1 if d["side"] == "buy" else -1) for d in deals)
        gross = sum(float(d["volume"]) for d in deals)
        avg = sum(float(d["volume"]) * float(d["open_price"]) for d in deals) / gross if gross else 0.0
        pnl = sum(float(d.get("profit") or 0) for d in deals)
        return Position(vol * self.oz_per_volume_unit(), avg, vol, pnl)

    def _market(self, side: str, volume: float, comment: str) -> dict:
        data = self._req("POST", f"/accounts/{self.account_id}/orders",
                         data={"ticker": self.symbol, "side": side, "type": "market", "volume": volume}) or {}
        return {"order_id": data.get("order_id"), "side": side, "volume": volume, "comment": comment}

    def close_all(self) -> list[str]:
        self._ensure()
        closed = []
        for d in self._open_deals():
            self._req("DELETE", f"/accounts/{self.account_id}/deals/{d['id']}")
            closed.append(str(d["id"]))
        return closed

    def set_position(self, target_oz: float, comment: str = "") -> dict | None:
        self._ensure()
        cur = self.position()
        target_vol = self._round_volume(target_oz / self.oz_per_volume_unit())
        target_vol = math.copysign(target_vol, target_oz) if target_vol else 0.0
        if abs(target_vol - cur.volume) < 1e-9:
            return None
        flips = cur.volume != 0 and (target_vol == 0 or (cur.volume > 0) != (target_vol > 0))
        shrinks_hedged = self._system != "netting" and abs(target_vol) < abs(cur.volume)
        actions: dict = {"closed_deals": [], "orders": []}
        base = cur.volume
        if flips or shrinks_hedged:
            actions["closed_deals"] = self.close_all()
            base = 0.0
        delta = self._round_volume(target_vol - base)
        if delta > 0:
            side = "buy" if target_vol - base > 0 else "sell"
            actions["orders"].append(self._market(side, delta, comment))
        bid, ask = self.quote()
        actions.update(target_volume=target_vol, previous_volume=cur.volume, bid=bid, ask=ask)
        return actions
