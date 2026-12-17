"""Vektorový backtesting s nákladmi, volatilitným cielením a walk-forward optimalizáciou."""
from __future__ import annotations

import itertools
import math
from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from . import indicators as ind
from .data import periods_per_year
from .strategies import REGISTRY


@dataclass
class Settings:
    initial_capital: float = 10_000.0
    commission_bps: float = 1.0      # poplatok v bázických bodoch z objemu obchodu
    slippage_bps: float = 2.0        # sklz / spread v bázických bodoch
    long_only: bool = False
    vol_target: float = 0.0          # cieľová ročná volatilita, napr. 0.15 = 15 %; 0 = vypnuté
    max_leverage: float = 1.0
    interval: str = "1d"

    @classmethod
    def from_dict(cls, d: dict | None) -> "Settings":
        d = d or {}
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


def target_positions(df: pd.DataFrame, key: str, params: dict | None, s: Settings) -> pd.Series:
    strat = REGISTRY[key]
    pos = strat.run(df, long_only=s.long_only, **(params or {}))
    if s.vol_target and s.vol_target > 0:
        rv = ind.realized_vol(df["close"], 20, periods_per_year(s.interval))
        scale = (s.vol_target / rv).replace([np.inf, -np.inf], np.nan).fillna(0.0)
        pos = pos * scale
    return pos.clip(-s.max_leverage, s.max_leverage)


def simulate(df: pd.DataFrame, pos: pd.Series, s: Settings) -> pd.DataFrame:
    """Pozícia z baru t sa drží počas baru t+1 (close-to-close). Náklady pri každej zmene pozície."""
    ret = df["close"].pct_change().fillna(0.0)
    held = pos.shift(1).fillna(0.0)
    turnover = held.diff().abs().fillna(held.abs())
    cost = turnover * (s.commission_bps + s.slippage_bps) / 1e4
    strat_ret = held * ret - cost
    equity = s.initial_capital * (1 + strat_ret).cumprod()
    bench = s.initial_capital * (1 + ret).cumprod()
    return pd.DataFrame({"close": df["close"], "position": held, "ret": strat_ret, "cost": cost,
                         "equity": equity, "benchmark": bench})


def metrics(ret: pd.Series, equity: pd.Series, ppy: float, position: pd.Series | None = None) -> dict:
    ret = ret.dropna()
    if len(ret) < 2:
        return {}
    years = len(ret) / ppy
    total = float((1 + ret).prod() - 1)
    cagr = (1 + total) ** (1 / years) - 1 if years > 0 and total > -1 else -1.0
    vol = ret.std() * math.sqrt(ppy)
    sharpe = ret.mean() / ret.std() * math.sqrt(ppy) if ret.std() > 0 else 0.0
    downside = ret[ret < 0].std()
    sortino = ret.mean() / downside * math.sqrt(ppy) if downside and downside > 0 else 0.0
    curve = (1 + ret).cumprod()
    dd = curve / curve.cummax() - 1
    max_dd = float(dd.min())
    calmar = cagr / abs(max_dd) if max_dd < 0 else 0.0
    out = {
        "total_return": total, "cagr": cagr, "volatility": vol, "sharpe": sharpe, "sortino": sortino,
        "max_drawdown": max_dd, "calmar": calmar, "years": years,
    }
    if position is not None:
        out["exposure"] = float((position.abs() > 1e-9).mean())
    return {k: (float(v) if v is not None and np.isfinite(v) else 0.0) for k, v in out.items()}


def extract_trades(sim: pd.DataFrame) -> list[dict]:
    """Obchod = súvislý úsek s rovnakým smerom pozície."""
    trades = []
    side = np.sign(sim["position"].to_numpy())
    closes = sim["close"].to_numpy()
    rets = sim["ret"].to_numpy()
    idx = sim.index
    start = None
    for i in range(len(side)):
        cur = side[i]
        prev = side[i - 1] if i > 0 else 0
        if cur != prev:
            if prev != 0 and start is not None:
                trades.append(_trade(idx, closes, rets, start, i, prev))
            start = i if cur != 0 else None
    if start is not None and side[-1] != 0:
        t = _trade(idx, closes, rets, start, len(side), side[-1])
        t["open"] = True
        trades.append(t)
    return trades


def _trade(idx, closes, rets, a, b, direction):
    entry_price = closes[a - 1] if a > 0 else closes[a]
    exit_price = closes[b - 1]
    pnl = float(np.prod(1 + rets[a:b]) - 1)
    return {"entry_time": idx[a - 1 if a > 0 else a].isoformat(), "exit_time": idx[b - 1].isoformat(),
            "side": "LONG" if direction > 0 else "SHORT", "entry_price": float(entry_price),
            "exit_price": float(exit_price), "pnl_pct": pnl, "bars": int(b - a), "open": False}


def trade_stats(trades: list[dict]) -> dict:
    closed = [t for t in trades if not t["open"]]
    if not closed:
        return {"trades": len(trades), "win_rate": 0.0, "profit_factor": 0.0, "avg_trade": 0.0,
                "best_trade": 0.0, "worst_trade": 0.0, "avg_bars": 0.0}
    p = np.array([t["pnl_pct"] for t in closed])
    gains, losses = p[p > 0].sum(), -p[p < 0].sum()
    return {"trades": len(trades), "win_rate": float((p > 0).mean()),
            "profit_factor": float(gains / losses) if losses > 0 else float("inf") if gains > 0 else 0.0,
            "avg_trade": float(p.mean()), "best_trade": float(p.max()), "worst_trade": float(p.min()),
            "avg_bars": float(np.mean([t["bars"] for t in closed]))}


def run_backtest(df: pd.DataFrame, key: str, params: dict | None = None, settings: dict | Settings | None = None,
                 include_series: bool = True) -> dict:
    s = settings if isinstance(settings, Settings) else Settings.from_dict(settings)
    pos = target_positions(df, key, params, s)
    sim = simulate(df, pos, s)
    ppy = periods_per_year(s.interval)
    trades = extract_trades(sim)
    m = metrics(sim["ret"], sim["equity"], ppy, sim["position"])
    m.update(trade_stats(trades))
    m["final_equity"] = float(sim["equity"].iloc[-1])
    m["total_costs_pct"] = float(sim["cost"].sum())
    bench = metrics(df["close"].pct_change().fillna(0.0), sim["benchmark"], ppy)
    res = {"strategy": key, "params": {**REGISTRY[key].defaults, **(params or {})}, "settings": asdict(s),
           "metrics": m, "benchmark": bench, "trades": trades[-500:],
           "current_position": float(pos.iloc[-1]) if len(pos) else 0.0,
           "start": df.index[0].isoformat(), "end": df.index[-1].isoformat(), "bars": len(df)}
    if include_series:
        dd = sim["equity"] / sim["equity"].cummax() - 1
        res["series"] = {
            "time": [int(t.timestamp()) for t in sim.index],
            "equity": sim["equity"].round(2).tolist(),
            "benchmark": sim["benchmark"].round(2).tolist(),
            "drawdown": dd.round(4).tolist(),
            "position": sim["position"].round(3).tolist(),
        }
    return res


def compare_all(df: pd.DataFrame, settings: dict | None = None, keys: list[str] | None = None) -> list[dict]:
    out = []
    for k in keys or list(REGISTRY):
        r = run_backtest(df, k, None, settings, include_series=True)
        out.append({"strategy": k, "name": REGISTRY[k].name, "metrics": r["metrics"],
                    "time": r["series"]["time"], "equity": r["series"]["equity"],
                    "current_position": r["current_position"]})
    return out


def _grid(key: str, max_combos: int = 36) -> list[dict]:
    g = REGISTRY[key].grid
    if not g:
        return [{}]
    keys = list(g)
    combos = [dict(zip(keys, vals)) for vals in itertools.product(*(g[k] for k in keys))]
    if len(combos) > max_combos:
        rng = np.random.default_rng(0)
        combos = [combos[i] for i in sorted(rng.choice(len(combos), max_combos, replace=False))]
    return combos


def walk_forward(df: pd.DataFrame, key: str, settings: dict | None = None, train_bars: int = 756,
                 test_bars: int = 252, objective: str = "sharpe") -> dict:
    """Walk-forward optimalizácia: na tréningovom okne vyber najlepšie parametre, otestuj na ďalšom okne.

    Výsledná krivka sa skladá IBA z out-of-sample úsekov, takže je realistickejším odhadom než
    optimalizácia na celej histórii (menej preučenia / overfittingu).
    """
    s = Settings.from_dict(settings)
    ppy = periods_per_year(s.interval)
    combos = _grid(key)
    if key == "ml_gbm":
        combos = combos[:4]
    n = len(df)
    oos_parts, windows = [], []
    t0 = train_bars
    while t0 < n:
        t1 = min(t0 + test_bars, n)
        best, best_score = None, -np.inf
        for c in combos:
            sim = simulate(df.iloc[:t0], target_positions(df.iloc[:t0], key, c, s), s)
            tr = sim["ret"].iloc[max(0, t0 - train_bars):]
            m = metrics(tr, (1 + tr).cumprod(), ppy)
            score = m.get(objective, -np.inf)
            if score > best_score:
                best, best_score = c, score
        sim = simulate(df.iloc[:t1], target_positions(df.iloc[:t1], key, best, s), s)
        part = sim["ret"].iloc[t0:t1]
        oos_parts.append(part)
        mo = metrics(part, (1 + part).cumprod(), ppy)
        windows.append({"train_start": df.index[t0 - train_bars].isoformat() if t0 - train_bars >= 0 else df.index[0].isoformat(),
                        "test_start": df.index[t0].isoformat(), "test_end": df.index[t1 - 1].isoformat(),
                        "params": best, "train_score": float(best_score) if np.isfinite(best_score) else 0.0,
                        "test_sharpe": mo.get("sharpe", 0.0), "test_return": mo.get("total_return", 0.0)})
        t0 = t1
    if not oos_parts:
        raise ValueError("Málo dát na walk-forward: zmenšite tréningové okno.")
    oos = pd.concat(oos_parts)
    eq = s.initial_capital * (1 + oos).cumprod()
    bench_ret = df["close"].pct_change().fillna(0.0).loc[oos.index]
    bench_eq = s.initial_capital * (1 + bench_ret).cumprod()
    return {"strategy": key, "objective": objective, "windows": windows, "metrics": metrics(oos, eq, ppy),
            "benchmark": metrics(bench_ret, bench_eq, ppy),
            "series": {"time": [int(t.timestamp()) for t in oos.index], "equity": eq.round(2).tolist(),
                       "benchmark": bench_eq.round(2).tolist()}}
