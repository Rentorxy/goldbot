"""Paper trading: simulovaný demo účet. Žiadne skutočné peniaze, žiadne napojenie na reálneho brokera.

Režimy:
- "live":   každých N sekúnd stiahne aktuálne dáta z Yahoo a podľa stratégie upraví pozíciu na demo účte.
- "replay": prehráva históriu bar po bare (zrýchlene) – na vyskúšanie bota aj keď je trh zatvorený.
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from . import data as data_mod
from .brokers import BrokerError, NotDemoAccountError, get_broker
from .backtest import Settings, target_positions

log = logging.getLogger(__name__)
STATE_FILE = Path(__file__).resolve().parent.parent / "data" / "paper_state.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class PaperConfig:
    symbol: str = "GC=F"
    interval: str = "1h"
    strategy: str = "ensemble"          # alebo "claude" = rozhoduje Claude AI
    params: dict = field(default_factory=dict)
    mode: str = "live"                  # live | replay
    poll_seconds: int = 60
    initial_capital: float = 10_000.0
    max_leverage: float = 1.0
    vol_target: float = 0.0
    long_only: bool = False
    commission_bps: float = 1.0
    slippage_bps: float = 2.0
    rebalance_threshold: float = 0.10   # obchoduj až keď sa cieľová expozícia zmení o >10 % kapitálu
    claude_min_interval_s: int = 900    # Claude sa pýtame najviac raz za 15 min (náklady API)
    broker: str = "local"               # local | rstockstrader | mt5  (iba DEMO účty)

    @classmethod
    def from_dict(cls, d: dict | None) -> "PaperConfig":
        d = d or {}
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


@dataclass
class Account:
    cash: float = 10_000.0
    units: float = 0.0                  # počet uncí (záporné = short)
    avg_price: float = 0.0
    realized_pnl: float = 0.0
    fees_paid: float = 0.0
    last_price: float = 0.0
    trades: list = field(default_factory=list)
    equity_history: list = field(default_factory=list)

    def equity(self, price: float | None = None) -> float:
        p = price if price is not None else self.last_price
        return self.cash + self.units * p

    def fill(self, units_delta: float, price: float, cfg: PaperConfig, reason: str, ts: str) -> dict:
        side = 1 if units_delta > 0 else -1
        px = price * (1 + side * cfg.slippage_bps / 1e4)
        fee = abs(units_delta) * px * cfg.commission_bps / 1e4
        realized = 0.0
        new_units = self.units + units_delta
        if self.units != 0 and (self.units > 0) != (units_delta > 0):  # zmenšenie / otočenie pozície
            closed = min(abs(units_delta), abs(self.units))
            realized = closed * (px - self.avg_price) * (1 if self.units > 0 else -1)
        if new_units == 0:
            self.avg_price = 0.0
        elif self.units == 0 or (self.units > 0) != (new_units > 0):
            self.avg_price = px
        elif abs(new_units) > abs(self.units):
            self.avg_price = (self.avg_price * abs(self.units) + px * abs(units_delta)) / abs(new_units)
        self.cash -= units_delta * px + fee
        self.units = new_units
        self.realized_pnl += realized - fee
        self.fees_paid += fee
        t = {"time": ts, "side": "BUY" if side > 0 else "SELL", "units": round(abs(units_delta), 4),
             "price": round(px, 2), "fee": round(fee, 2), "realized_pnl": round(realized, 2),
             "position_after": round(self.units, 4), "reason": reason}
        self.trades.append(t)
        self.trades = self.trades[-1000:]
        return t


class PaperTrader:
    def __init__(self, advisor=None):
        self.cfg = PaperConfig()
        self.acc = Account()
        self.running = False
        self.log: list[dict] = []
        self.last_signal: dict = {}
        self.advisor = advisor          # funkcia(df, cfg) -> dict {target, confidence, reasoning}
        self._task: asyncio.Task | None = None
        self._lock = threading.Lock()
        self._replay_df: pd.DataFrame | None = None
        self._replay_i = 0
        self._last_claude = 0.0
        self._broker = None
        self.broker_state: dict = {}
        self.load()

    # ---------------------------------------------------------------- persistencia
    def save(self):
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps({"config": asdict(self.cfg), "account": asdict(self.acc),
                                          "log": self.log[-300:], "last_signal": self.last_signal}, default=str))

    def load(self):
        if STATE_FILE.exists():
            try:
                st = json.loads(STATE_FILE.read_text())
                self.cfg = PaperConfig.from_dict(st.get("config"))
                self.acc = Account(**st.get("account", {}))
                self.log = st.get("log", [])
                self.last_signal = st.get("last_signal", {})
            except Exception as exc:  # noqa: BLE001
                log.warning("Nepodarilo sa načítať stav paper účtu: %s", exc)

    def _log(self, level: str, msg: str):
        self.log.append({"time": _now(), "level": level, "msg": msg})
        self.log = self.log[-300:]
        getattr(log, "warning" if level == "error" else "info")(msg)

    # ---------------------------------------------------------------- ovládanie
    def reset(self, cfg: dict | None = None):
        with self._lock:
            if cfg:
                self.cfg = PaperConfig.from_dict({**asdict(self.cfg), **cfg})
            self.acc = Account(cash=self.cfg.initial_capital)
            self.log, self.last_signal = [], {}
            self._replay_df, self._replay_i = None, 0
            self._log("info", f"Demo účet resetovaný, kapitál {self.cfg.initial_capital:,.0f} USD")
            self.save()

    def configure(self, cfg: dict):
        with self._lock:
            old_broker = self.cfg.broker
            self.cfg = PaperConfig.from_dict({**asdict(self.cfg), **cfg})
            self._replay_df, self._replay_i = None, 0
            self._broker, self.broker_state = None, {}
            if old_broker != self.cfg.broker:
                self.acc.equity_history, self.acc.trades = [], []
            if self.cfg.broker != "local" and self.cfg.mode == "replay":
                self.cfg.mode = "live"
                self._log("info", "Pri napojení na brokera beží bot vždy v režime Live.")
            self._log("info", f"Nastavenia: {self.cfg.strategy} na {self.cfg.symbol} {self.cfg.interval}, "
                              f"režim {self.cfg.mode}, broker {self.cfg.broker}")
            self.save()

    async def start(self):
        if self.running:
            return
        self.running = True
        self._log("info", "Bot spustený (DEMO režim – žiadne skutočné peniaze)")
        self._task = asyncio.create_task(self._loop())

    async def stop(self):
        self.running = False
        if self._task:
            self._task.cancel()
            self._task = None
        self._log("info", "Bot zastavený")
        self.save()

    async def _loop(self):
        while self.running:
            try:
                await asyncio.to_thread(self.step)
            except NotDemoAccountError as exc:
                self._log("error", f"{exc} Bot zastavený.")
                self.running = False
                self.save()
                return
            except Exception as exc:  # noqa: BLE001
                self._log("error", f"Chyba v kroku: {exc}")
            wait = 1.0 if self.cfg.mode == "replay" else max(10, self.cfg.poll_seconds)
            await asyncio.sleep(wait)

    # ---------------------------------------------------------------- jeden krok
    def _data(self) -> tuple[pd.DataFrame, float, str]:
        cfg = self.cfg
        if cfg.mode == "replay":
            if self._replay_df is None:
                full, _ = data_mod.load(cfg.symbol, cfg.interval, max_cache_age_s=86400)
                self._replay_df = full
                self._replay_i = min(len(full) - 1, max(300, int(len(full) * 0.7)))
            self._replay_i = min(self._replay_i + 1, len(self._replay_df))
            df = self._replay_df.iloc[: self._replay_i]
            return df, float(df["close"].iloc[-1]), df.index[-1].isoformat()
        df, _ = data_mod.load(cfg.symbol, cfg.interval, max_cache_age_s=max(30, cfg.poll_seconds - 5))
        price = data_mod.latest_price(cfg.symbol) or float(df["close"].iloc[-1])
        return df, price, _now()

    def _target(self, df: pd.DataFrame, price: float, ts: str) -> tuple[float, str]:
        cfg = self.cfg
        if cfg.strategy == "claude":
            target, reason = self._claude_target(df)
        else:
            s = Settings(long_only=cfg.long_only, vol_target=cfg.vol_target, max_leverage=cfg.max_leverage,
                         interval=cfg.interval)
            target = float(target_positions(df, cfg.strategy, cfg.params, s).iloc[-1])
            reason = f"{cfg.strategy}: cieľ {target:+.2f}"
            self.last_signal = {"time": ts, "target": target, "source": cfg.strategy, "price": price}
        target = max(-cfg.max_leverage, min(cfg.max_leverage, target))
        if cfg.long_only:
            target = max(0.0, target)
        return target, reason

    def step(self) -> dict:
        with self._lock:
            if self.cfg.broker != "local":
                return self._step_broker()
            cfg = self.cfg
            df, price, ts = self._data()
            self.acc.last_price = price
            equity = self.acc.equity(price)
            target, reason = self._target(df, price, ts)
            cur_expo = self.acc.units * price / equity if equity > 0 else 0.0
            trade = None
            if abs(target - cur_expo) >= cfg.rebalance_threshold or (target == 0 and self.acc.units != 0):
                target_units = 0.0 if target == 0 else target * equity / price
                delta = target_units - self.acc.units
                if abs(delta) > 1e-6:
                    trade = self.acc.fill(delta, price, cfg, reason, ts)
                    self._log("trade", f"{trade['side']} {trade['units']} oz @ {trade['price']} ({reason})")
            self.acc.equity_history.append({"time": ts, "equity": round(self.acc.equity(price), 2), "price": price})
            self.acc.equity_history = self.acc.equity_history[-5000:]
            self.save()
            return {"price": price, "target": target, "trade": trade}

    def broker(self):
        if self._broker is None:
            self._broker = get_broker(self.cfg.broker)
            info = self._broker.connect()
            self._log("info", f"Pripojené k {self.cfg.broker}: demo účet {info.account_id} ({info.currency}), "
                              f"equity {info.equity:,.2f}")
        return self._broker

    def _step_broker(self) -> dict:
        """Obchodovanie na DEMO účte u brokera. Signál sa počíta z dát Yahoo, príkazy idú k brokerovi."""
        cfg = self.cfg
        b = self.broker()
        df, _ = data_mod.load(cfg.symbol, cfg.interval, max_cache_age_s=max(30, cfg.poll_seconds - 5))
        bid, ask = b.quote()
        price = (bid + ask) / 2
        acc = b.account()
        if not acc.is_demo:  # dvojitá poistka
            raise BrokerError("Účet nie je demo – obchodovanie zastavené.")
        pos = b.position()
        ts = _now()
        target, reason = self._target(df, price, ts)
        equity = acc.equity
        cur_expo = pos.units_oz * price / equity if equity > 0 else 0.0
        trade = None
        if abs(target - cur_expo) >= cfg.rebalance_threshold or (target == 0 and pos.units_oz != 0):
            res = b.set_position(target * equity / price if target else 0.0, reason)
            if res:
                new_pos = b.position()
                d = new_pos.units_oz - pos.units_oz
                trade = {"time": ts, "side": "BUY" if d > 0 else "SELL", "units": round(abs(d), 4),
                         "price": round(ask if d > 0 else bid, 2), "fee": 0.0,
                         "realized_pnl": 0.0, "position_after": round(new_pos.units_oz, 4),
                         "reason": f"{reason} · {cfg.broker}", "broker": res}
                self.acc.trades.append(trade)
                self.acc.trades = self.acc.trades[-1000:]
                self._log("trade", f"[{cfg.broker}] {trade['side']} {trade['units']} oz @ ~{trade['price']} ({reason})")
                pos, acc = new_pos, b.account()
        self.acc.last_price = price
        self.acc.equity_history.append({"time": ts, "equity": round(acc.equity, 2), "price": price})
        self.acc.equity_history = self.acc.equity_history[-5000:]
        self.broker_state = {"broker": cfg.broker, "symbol": b.symbol, "account": acc.__dict__ | {"extra": None},
                             "position": pos.__dict__, "bid": bid, "ask": ask, "time": ts}
        self.save()
        return {"price": price, "target": target, "trade": trade}

    def _claude_target(self, df: pd.DataFrame) -> tuple[float, str]:
        if self.advisor is None:
            raise RuntimeError("Claude AI nie je nastavený (chýba ANTHROPIC_API_KEY)")
        if time.time() - self._last_claude < self.cfg.claude_min_interval_s and self.last_signal.get("source") == "claude":
            return float(self.last_signal.get("target", 0.0)), "claude (predchádzajúci signál)"
        sig = self.advisor(df, self.cfg)
        self._last_claude = time.time()
        self.last_signal = {**sig, "time": _now(), "source": "claude"}
        self._log("info", f"Claude: {sig.get('action')} ({sig.get('confidence', 0):.0%}) – {sig.get('reasoning', '')[:200]}")
        return float(sig.get("target", 0.0)), f"claude: {sig.get('action')}"

    # ---------------------------------------------------------------- stav pre UI
    def status(self) -> dict:
        p = self.acc.last_price
        eq = self.acc.equity(p) if p else self.acc.cash
        unreal = self.acc.units * (p - self.acc.avg_price) if self.acc.units and p else 0.0
        if self.cfg.broker != "local" and self.broker_state:
            ba, bp = self.broker_state["account"], self.broker_state["position"]
            p = self.acc.last_price
            eq = ba["equity"]
            first = self.acc.equity_history[0]["equity"] if self.acc.equity_history else eq
            return {"running": self.running, "config": asdict(self.cfg), "demo": True, "broker": self.broker_state,
                    "account": {"cash": ba["balance"], "units": bp["units_oz"], "avg_price": bp["avg_price"],
                                "last_price": p, "equity": eq, "unrealized_pnl": bp["unrealized_pnl"],
                                "realized_pnl": eq - first - bp["unrealized_pnl"], "fees_paid": 0.0,
                                "return_pct": eq / first - 1 if first else 0, "start_equity": first,
                                "exposure": bp["units_oz"] * p / eq if eq and p else 0.0},
                    "trades": self.acc.trades[-100:][::-1], "equity_history": self.acc.equity_history[-2000:],
                    "log": self.log[-100:][::-1], "last_signal": self.last_signal}
        return {"running": self.running, "config": asdict(self.cfg), "demo": True,
                "account": {"cash": self.acc.cash, "units": self.acc.units, "avg_price": self.acc.avg_price,
                            "last_price": p, "equity": eq, "unrealized_pnl": unreal,
                            "realized_pnl": self.acc.realized_pnl, "fees_paid": self.acc.fees_paid,
                            "return_pct": eq / self.cfg.initial_capital - 1 if self.cfg.initial_capital else 0,
                            "exposure": self.acc.units * p / eq if eq and p else 0.0},
                "trades": self.acc.trades[-100:][::-1], "equity_history": self.acc.equity_history[-2000:],
                "log": self.log[-100:][::-1], "last_signal": self.last_signal}
