"""Načítanie trhových dát pre zlato.

Zdroje:
- Yahoo Finance cez `yfinance` (zadarmo, bez účtu): GC=F (futures na zlato), GLD (ETF), MGC=F (micro futures).
- CSV súbor so stĺpcami date, open, high, low, close[, volume].
- "synthetic": syntetické dáta na test bez internetu (NIE sú to skutočné ceny).
"""
from __future__ import annotations

import logging
import time
from pathlib import Path

import numpy as np
import pandas as pd

log = logging.getLogger(__name__)

CACHE_DIR = Path(__file__).resolve().parent.parent / "data" / "cache"

SYMBOLS = {
    "GC=F": "Zlato – COMEX futures (USD/oz)",
    "MGC=F": "Zlato – Micro futures",
    "GLD": "SPDR Gold ETF",
    "IAU": "iShares Gold ETF",
    "synthetic": "Syntetické dáta (test bez internetu)",
}

# Max. história, ktorú Yahoo dáva pre daný interval.
INTERVAL_PERIOD = {"1d": "max", "1h": "730d", "30m": "60d", "15m": "60d", "5m": "60d"}

# Počet barov za rok (zlato sa obchoduje ~23 h denne, 5 dní v týždni).
PERIODS_PER_YEAR = {"1d": 252, "1h": 252 * 23, "30m": 252 * 46, "15m": 252 * 92, "5m": 252 * 276}


def periods_per_year(interval: str) -> float:
    return PERIODS_PER_YEAR.get(interval, 252)


def _normalize(df: pd.DataFrame) -> pd.DataFrame:
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df.rename(columns={c: str(c).lower().replace(" ", "_") for c in df.columns})
    if "adj_close" in df.columns and "close" not in df.columns:
        df["close"] = df["adj_close"]
    keep = [c for c in ["open", "high", "low", "close", "volume"] if c in df.columns]
    df = df[keep].copy()
    if "volume" not in df.columns:
        df["volume"] = 0.0
    df.index = pd.to_datetime(df.index, utc=True)
    df.index.name = "date"
    df = df[~df.index.duplicated(keep="last")].sort_index()
    return df.dropna(subset=["open", "high", "low", "close"])


def synthetic(n: int = 2500, seed: int = 1, interval: str = "1d", start_price: float = 1800.0) -> pd.DataFrame:
    """Syntetický cenový rad s trendovými a bočnými režimami (iba na testovanie)."""
    rng = np.random.default_rng(seed)
    ppy = periods_per_year(interval)
    vol = 0.15 / np.sqrt(ppy)
    regime_drift = np.repeat(rng.normal(0, 0.25, n // 120 + 1), 120)[:n] / ppy
    rets = regime_drift + 0.06 / ppy + rng.standard_t(5, n) * vol * 0.8
    close = start_price * np.exp(np.cumsum(rets))
    open_ = np.r_[start_price, close[:-1]]
    spread = np.abs(rng.normal(0, vol, n)) * close
    high = np.maximum(open_, close) + spread
    low = np.minimum(open_, close) - spread
    freq = {"1d": "B", "1h": "h", "30m": "30min", "15m": "15min", "5m": "5min"}.get(interval, "B")
    idx = pd.date_range(end=pd.Timestamp.now(tz="UTC").floor("D"), periods=n, freq=freq)
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close, "volume": 0.0}, index=idx).rename_axis("date")


def load_csv(path: str | Path) -> pd.DataFrame:
    df = pd.read_csv(path)
    date_col = next((c for c in df.columns if c.lower() in ("date", "datetime", "time", "timestamp")), df.columns[0])
    df = df.set_index(date_col)
    return _normalize(df)


def load(symbol: str = "GC=F", interval: str = "1d", start: str | None = None, end: str | None = None,
         use_cache: bool = True, max_cache_age_s: int = 3600) -> tuple[pd.DataFrame, str]:
    """Vráti (dáta, zdroj). Pri zlyhaní sťahovania použije cache; inak vyhodí chybu."""
    if symbol == "synthetic":
        n = 2500 if interval == "1d" else 4000
        df = synthetic(n=n, interval=interval)
        return _slice(df, start, end), "synthetic"

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache = CACHE_DIR / f"{symbol.replace('=', '_')}_{interval}.csv"
    if use_cache and cache.exists() and time.time() - cache.stat().st_mtime < max_cache_age_s:
        return _slice(load_csv(cache), start, end), "cache"
    try:
        import yfinance as yf

        raw = yf.download(symbol, period=INTERVAL_PERIOD.get(interval, "max"), interval=interval,
                          auto_adjust=True, progress=False, threads=False)
        if raw is None or raw.empty:
            raise RuntimeError(f"Yahoo nevrátil žiadne dáta pre {symbol} {interval}")
        df = _normalize(raw)
        df.to_csv(cache)
        return _slice(df, start, end), "yahoo"
    except Exception as exc:  # noqa: BLE001
        if cache.exists():
            log.warning("Sťahovanie zlyhalo (%s), používam starú cache", exc)
            return _slice(load_csv(cache), start, end), "cache (stará)"
        raise RuntimeError(f"Nepodarilo sa stiahnuť dáta pre {symbol}: {exc}") from exc


def latest_price(symbol: str = "GC=F") -> float | None:
    """Posledná známa cena (1-minútové dáta z Yahoo, oneskorenie ~15 min pri futures)."""
    if symbol == "synthetic":
        return None
    try:
        import yfinance as yf

        raw = yf.download(symbol, period="1d", interval="1m", progress=False, threads=False, auto_adjust=True)
        if raw is None or raw.empty:
            return None
        return float(_normalize(raw)["close"].iloc[-1])
    except Exception:  # noqa: BLE001
        return None


def _slice(df: pd.DataFrame, start: str | None, end: str | None) -> pd.DataFrame:
    if start:
        df = df[df.index >= pd.Timestamp(start, tz="UTC")]
    if end:
        df = df[df.index <= pd.Timestamp(end, tz="UTC")]
    return df
