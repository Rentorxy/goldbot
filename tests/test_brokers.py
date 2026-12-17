"""Testy adaptérov RoboForex proti falošným serverom (bez skutočného účtu)."""
import sys
import types
from types import SimpleNamespace as NS

import httpx
import pytest

from goldbot.brokers import NotDemoAccountError
from goldbot.brokers.rstockstrader import RStocksTraderBroker


# ---------------------------------------------------------------- R StocksTrader fake
class FakeRST:
    def __init__(self, acc_type="demo", system="netting"):
        self.acc = {"id": "93012898", "name": "Demo", "type": acc_type, "system": system, "currency": "USD", "status": "enabled"}
        self.deals = {}
        self.n = 0
        self.price = 2400.0

    def handler(self, req: httpx.Request):
        assert req.headers["Authorization"] == "Bearer TKN"
        p = req.url.path.replace("/api/v1", "")
        ok = lambda d=None: httpx.Response(200, json={"code": "ok", **({"data": d} if d is not None else {})})
        if p == "/accounts":
            return ok([self.acc])
        if p == "/accounts/93012898":
            pnl = sum((self.price - d["open_price"]) * d["volume"] * (1 if d["side"] == "buy" else -1) for d in self.deals.values())
            return ok({"margin": {"balance": 10000, "unrealized_pl": pnl, "equity": 10000 + pnl, "margin": 0, "free_margin": 0}})
        if p == "/accounts/93012898/instruments":
            return ok([{"ticker": "XAUUSD", "description": "Gold vs USD", "contract_size": 1, "units": "oz",
                        "min_volume": 0.01, "max_volume": 1000, "volume_step": 0.01, "min_tick": 0.01, "leverage": 0.05, "trade_mode": "full"}])
        if p == "/accounts/93012898/instruments/XAUUSD/quote":
            return ok({"bid_price": self.price - 0.2, "ask_price": self.price + 0.2, "last_price": self.price})
        if p == "/accounts/93012898/deals" and req.method == "GET":
            return ok(list(self.deals.values()))
        if p.startswith("/accounts/93012898/deals/") and req.method == "DELETE":
            self.deals.pop(p.rsplit("/", 1)[1])
            return ok()
        if p == "/accounts/93012898/orders" and req.method == "POST":
            f = dict(x.split("=") for x in req.content.decode().split("&"))
            assert f["type"] == "market" and f["ticker"] == "XAUUSD"
            vol, side = float(f["volume"]), f["side"]
            # netting: protismerný príkaz zmenší existujúcu pozíciu
            if self.acc["system"] == "netting" and self.deals:
                d = next(iter(self.deals.values()))
                if d["side"] != side:
                    d["volume"] = round(d["volume"] - vol, 8)
                    if d["volume"] <= 0:
                        self.deals.clear()
                    return ok({"order_id": "x"})
                d["volume"] = round(d["volume"] + vol, 8)
                return ok({"order_id": "x"})
            self.n += 1
            self.deals[str(self.n)] = {"id": str(self.n), "ticker": "XAUUSD", "volume": vol, "side": side,
                                       "open_price": self.price, "open_time": 0, "profit": 0, "status": "open"}
            return ok({"order_id": str(self.n)})
        return httpx.Response(404, json={"code": "not_found", "msg": p})


def make(fake):
    import goldbot.brokers.rstockstrader as m
    m.MIN_INTERVAL = 0
    client = httpx.Client(base_url="https://api.test/api/v1", transport=httpx.MockTransport(fake.handler))
    return RStocksTraderBroker("TKN", None, "XAUUSD", client=client)


def test_rst_rejects_real_account():
    with pytest.raises(NotDemoAccountError):
        make(FakeRST(acc_type="real")).connect()


@pytest.mark.parametrize("system", ["netting", "hedging"])
def test_rst_long_flip_flat(system):
    f = FakeRST(system=system)
    b = make(f)
    info = b.connect()
    assert info.is_demo and info.equity == 10000
    b.set_position(2.0)
    assert b.position().units_oz == pytest.approx(2.0)
    b.set_position(1.0)
    assert b.position().units_oz == pytest.approx(1.0)
    b.set_position(-1.5)
    assert b.position().units_oz == pytest.approx(-1.5)
    assert b.set_position(-1.5) is None  # bez zmeny
    b.set_position(0.0)
    assert b.position().units_oz == 0
    assert b.set_position(0.004) is None  # pod minimálnym objemom


def test_rst_paper_trader_step(monkeypatch, tmp_path):
    from goldbot import data, paper
    f = FakeRST()
    monkeypatch.setattr(paper, "STATE_FILE", tmp_path / "s.json")
    monkeypatch.setattr(paper, "get_broker", lambda name: make(f))
    monkeypatch.setattr(data, "load", lambda *a, **k: (data.synthetic(n=600), "synthetic"))
    t = paper.PaperTrader()
    t.configure({"broker": "rstockstrader", "strategy": "ema_cross", "symbol": "GC=F", "interval": "1d"})
    r = t.step()
    st = t.status()
    assert st["broker"]["account"]["is_demo"]
    if r["target"] != 0:
        assert r["trade"] and f.deals
        assert st["account"]["units"] == pytest.approx(round(r["target"] * 10000 / 2400, 2), abs=0.011)


# ---------------------------------------------------------------- MT5 fake
def fake_mt5(trade_mode=0):
    m = types.ModuleType("MetaTrader5")
    m.ACCOUNT_TRADE_MODE_DEMO, m.ACCOUNT_MARGIN_MODE_RETAIL_HEDGING = 0, 2
    m.POSITION_TYPE_BUY, m.POSITION_TYPE_SELL = 0, 1
    m.ORDER_TYPE_BUY, m.ORDER_TYPE_SELL = 0, 1
    m.TRADE_ACTION_DEAL, m.ORDER_TIME_GTC = 1, 0
    m.ORDER_FILLING_FOK, m.ORDER_FILLING_IOC, m.ORDER_FILLING_RETURN = 0, 1, 2
    m.TRADE_RETCODE_DONE = 10009
    pos = {}
    cnt = [0]
    m.initialize = lambda **k: True
    m.shutdown = lambda: None
    m.last_error = lambda: (0, "ok")
    m.account_info = lambda: NS(login=1, name="Demo", currency="USD", equity=10000.0, balance=10000.0,
                                trade_mode=trade_mode, server="RoboForex-Demo", leverage=100, margin_mode=2)
    m.symbol_select = lambda s, v: True
    m.symbol_info = lambda s: NS(trade_contract_size=100.0, volume_step=0.01, volume_min=0.01, volume_max=100.0, filling_mode=1)
    m.symbol_info_tick = lambda s: NS(bid=2399.8, ask=2400.2)
    m.positions_get = lambda symbol=None: list(pos.values())

    def order_send(req):
        if req.get("position"):
            pos.pop(req["position"])
        else:
            cnt[0] += 1
            pos[cnt[0]] = NS(ticket=cnt[0], magic=req["magic"], volume=req["volume"], type=req["type"],
                             price_open=req["price"], profit=0.0)
        return NS(retcode=10009, order=1, deal=1, price=req["price"], volume=req["volume"], comment="done")
    m.order_send = order_send
    return m


def test_mt5(monkeypatch):
    monkeypatch.setitem(sys.modules, "MetaTrader5", fake_mt5())
    from goldbot.brokers.mt5 import MT5Broker
    b = MT5Broker(1, "x", "RoboForex-Demo")
    b.connect()
    b.set_position(250)           # 250 oz = 2.5 lotu
    assert b.position().volume == pytest.approx(2.5)
    b.set_position(-100)
    assert b.position().volume == pytest.approx(-1.0)
    b.set_position(0)
    assert b.position().volume == 0


def test_mt5_rejects_real(monkeypatch):
    monkeypatch.setitem(sys.modules, "MetaTrader5", fake_mt5(trade_mode=2))
    from goldbot.brokers.mt5 import MT5Broker
    with pytest.raises(NotDemoAccountError):
        MT5Broker(1, "x", "RoboForex-Pro").connect()
