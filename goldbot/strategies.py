"""Obchodné stratégie.

Každá stratégia dostane OHLCV dáta a vráti cieľovú pozíciu pre každý bar v rozsahu -1 (plný short)
až +1 (plný long). Pozícia vypočítaná na close baru t sa v backteste uplatní až od baru t+1,
takže stratégie nemôžu "vidieť do budúcnosti".
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import numpy as np
import pandas as pd

from . import indicators as ind


@dataclass
class Strategy:
    key: str
    name: str
    family: str
    description: str
    fn: Callable[..., pd.Series]
    defaults: dict
    grid: dict = field(default_factory=dict)  # rozsahy pre optimalizáciu / walk-forward

    def run(self, df: pd.DataFrame, long_only: bool = False, **params) -> pd.Series:
        p = {**self.defaults, **{k: v for k, v in params.items() if k in self.defaults}}
        pos = self.fn(df, **p).reindex(df.index).astype(float).fillna(0.0).clip(-1, 1)
        if long_only:
            pos = pos.clip(lower=0)
        return pos


def _hold(entries_long: pd.Series, exits_long: pd.Series, entries_short: pd.Series, exits_short: pd.Series) -> pd.Series:
    """Stavový automat: vstup/výstup podľa signálov, inak drž pozíciu."""
    el, xl, es, xs = (s.fillna(False).to_numpy() for s in (entries_long, exits_long, entries_short, exits_short))
    out = np.zeros(len(el))
    pos = 0.0
    for i in range(len(el)):
        if pos > 0 and xl[i]:
            pos = 0.0
        elif pos < 0 and xs[i]:
            pos = 0.0
        if pos == 0:
            if el[i]:
                pos = 1.0
            elif es[i]:
                pos = -1.0
        out[i] = pos
    return pd.Series(out, index=entries_long.index)


# ---------------------------------------------------------------- trendové stratégie

def donchian_breakout(df, entry: int = 55, exit: int = 20):
    """Prieraz Donchianovho kanála (štýl "Turtle"): vstup na N-barovom maxime/minime, výstup na kratšom kanáli."""
    hi_e = df["high"].rolling(entry).max().shift(1)
    lo_e = df["low"].rolling(entry).min().shift(1)
    hi_x = df["high"].rolling(exit).max().shift(1)
    lo_x = df["low"].rolling(exit).min().shift(1)
    c = df["close"]
    return _hold(c > hi_e, c < lo_x, c < lo_e, c > hi_x)


def ema_cross(df, fast: int = 50, slow: int = 200):
    """Kríženie exponenciálnych priemerov: long nad, short pod."""
    f, s = ind.ema(df["close"], fast), ind.ema(df["close"], slow)
    return np.sign(f - s).where(s.notna())


def tsmom(df, lookbacks: str = "21,63,126,252"):
    """Time-series momentum (Moskowitz, Ooi, Pedersen 2012): priemer znamienok výnosov za viac horizontov."""
    lbs = [int(x) for x in str(lookbacks).split(",") if x.strip()]
    sig = sum(np.sign(df["close"].pct_change(lb)) for lb in lbs) / len(lbs)
    return sig.where(df["close"].pct_change(max(lbs)).notna())


def supertrend_strategy(df, period: int = 10, mult: float = 3.0):
    """Supertrend (ATR pásma) – sleduje trend, prepína pri prerazení pásma."""
    return ind.supertrend(df, period, mult)


# ---------------------------------------------------------------- mean reversion

def rsi2_reversion(df, rsi_len: int = 2, lower: float = 10, upper: float = 90, trend_len: int = 200, exit_len: int = 5):
    """Connorsova RSI(2): kupuj prepredané poklesy v rastovom trende (nad SMA200), výstup nad SMA5. Symetricky short."""
    c = df["close"]
    r = ind.rsi(c, rsi_len)
    trend = ind.sma(c, trend_len)
    ex = ind.sma(c, exit_len)
    return _hold((r < lower) & (c > trend), c > ex, (r > upper) & (c < trend), c < ex)


def bollinger_reversion(df, length: int = 20, entry_z: float = 2.0, exit_z: float = 0.0, adx_max: float = 25):
    """Návrat k priemeru z Bollingerových pásiem, len v bočnom trhu (ADX pod prahom)."""
    z = ind.zscore(df["close"], length)
    calm = ind.adx(df, 14) < adx_max
    return _hold((z < -entry_z) & calm, z > -exit_z, (z > entry_z) & calm, z < exit_z)


# ---------------------------------------------------------------- strojové učenie

def _features(df: pd.DataFrame) -> pd.DataFrame:
    c = df["close"]
    r = c.pct_change()
    f = pd.DataFrame(index=df.index)
    for k in (1, 2, 3, 5, 10, 21, 63):
        f[f"ret_{k}"] = c.pct_change(k)
    f["vol_10"] = r.rolling(10).std()
    f["vol_21"] = r.rolling(21).std()
    f["vol_ratio"] = f["vol_10"] / f["vol_21"]
    f["rsi_2"] = ind.rsi(c, 2)
    f["rsi_14"] = ind.rsi(c, 14)
    f["dist_ema20"] = c / ind.ema(c, 20) - 1
    f["dist_ema50"] = c / ind.ema(c, 50) - 1
    f["dist_ema200"] = c / ind.ema(c, 200) - 1
    f["z_20"] = ind.zscore(c, 20)
    f["atr_pct"] = ind.atr(df, 14) / c
    f["adx"] = ind.adx(df, 14)
    f["range_pos"] = (c - df["low"].rolling(20).min()) / (df["high"].rolling(20).max() - df["low"].rolling(20).min())
    f["dow"] = df.index.day_of_week
    return f


def ml_gradient_boosting(df, horizon: int = 5, min_train: int = 500, retrain_every: int = 63,
                         threshold: float = 0.55):
    """Gradient boosting (scikit-learn) trénovaný postupne (walk-forward) na technických črtách.

    V čase t sa model učí iba na baroch, ktorých výsledok (výnos za `horizon` barov) bol v čase t už známy.
    """
    from sklearn.ensemble import HistGradientBoostingClassifier

    X = _features(df).replace([np.inf, -np.inf], np.nan)
    fwd = df["close"].shift(-horizon) / df["close"] - 1
    y = (fwd > 0).astype(int)
    out = pd.Series(0.0, index=df.index)
    n = len(df)
    start = max(min_train, 250)
    for t in range(start, n, retrain_every):
        train_end = t - horizon  # posledný bar so známym výsledkom
        mask = np.arange(n) < train_end
        Xtr, ytr = X[mask], y[mask]
        ok = Xtr.notna().all(axis=1) & fwd[mask].notna()
        if ok.sum() < 200:
            continue
        model = HistGradientBoostingClassifier(max_iter=200, learning_rate=0.05, max_depth=3,
                                               l2_regularization=1.0, random_state=0)
        model.fit(Xtr[ok], ytr[ok])
        seg = slice(t, min(t + retrain_every, n))
        Xte = X.iloc[seg]
        good = Xte.notna().all(axis=1)
        if good.any():
            p = model.predict_proba(Xte[good])[:, 1]
            pos = np.where(p > threshold, 1.0, np.where(p < 1 - threshold, -1.0, 0.0))
            out.loc[Xte.index[good]] = pos
    return out


# ---------------------------------------------------------------- ensemble

ENSEMBLE_MEMBERS = ("donchian", "tsmom", "supertrend", "rsi2")


def ensemble(df, members: str = ",".join(ENSEMBLE_MEMBERS)):
    """Priemer pozícií viacerých nekorelovaných stratégií (trend + návrat k priemeru) – stabilnejšia krivka."""
    keys = [k.strip() for k in str(members).split(",") if k.strip() in REGISTRY and k.strip() != "ensemble"]
    if not keys:
        return pd.Series(0.0, index=df.index)
    return sum(REGISTRY[k].run(df) for k in keys) / len(keys)


REGISTRY: dict[str, Strategy] = {
    s.key: s
    for s in [
        Strategy("donchian", "Donchian prieraz (Turtle)", "Trend",
                 donchian_breakout.__doc__, donchian_breakout, {"entry": 55, "exit": 20},
                 {"entry": [20, 40, 55, 80], "exit": [10, 20, 30]}),
        Strategy("ema_cross", "EMA kríženie", "Trend", ema_cross.__doc__, ema_cross,
                 {"fast": 50, "slow": 200}, {"fast": [10, 20, 50], "slow": [100, 150, 200]}),
        Strategy("tsmom", "Time-series momentum", "Trend", tsmom.__doc__, tsmom,
                 {"lookbacks": "21,63,126,252"},
                 {"lookbacks": ["21,63,126,252", "63,126,252", "21,63", "126,252"]}),
        Strategy("supertrend", "Supertrend (ATR)", "Trend", supertrend_strategy.__doc__, supertrend_strategy,
                 {"period": 10, "mult": 3.0}, {"period": [7, 10, 14], "mult": [2.0, 3.0, 4.0]}),
        Strategy("rsi2", "RSI(2) návrat k priemeru", "Mean reversion", rsi2_reversion.__doc__, rsi2_reversion,
                 {"rsi_len": 2, "lower": 10, "upper": 90, "trend_len": 200, "exit_len": 5},
                 {"lower": [5, 10, 15], "upper": [85, 90, 95], "trend_len": [100, 200]}),
        Strategy("bollinger", "Bollinger + ADX filter", "Mean reversion", bollinger_reversion.__doc__,
                 bollinger_reversion, {"length": 20, "entry_z": 2.0, "exit_z": 0.0, "adx_max": 25},
                 {"length": [10, 20, 30], "entry_z": [1.5, 2.0, 2.5], "adx_max": [20, 25, 30]}),
        Strategy("ml_gbm", "ML Gradient Boosting", "Strojové učenie", ml_gradient_boosting.__doc__,
                 ml_gradient_boosting, {"horizon": 5, "min_train": 500, "retrain_every": 63, "threshold": 0.55},
                 {"horizon": [3, 5, 10], "threshold": [0.52, 0.55, 0.6]}),
        Strategy("ensemble", "Ensemble (kombinácia)", "Kombinácia", ensemble.__doc__, ensemble,
                 {"members": ",".join(ENSEMBLE_MEMBERS)}, {}),
    ]
}


def describe() -> list[dict]:
    return [
        {"key": s.key, "name": s.name, "family": s.family,
         "description": " ".join((s.description or "").split()), "defaults": s.defaults, "grid": s.grid}
        for s in REGISTRY.values()
    ]
