"""Prepojenie s Claude AI (Anthropic API).

Funkcie:
- analyze_backtest: Claude zhodnotí výsledky backtestu (riziká, preučenie, návrhy na zlepšenie).
- chat:             rozhovor o trhu so zlatom a o stratégiách, s aktuálnym kontextom z bota.
- trade_signal:     Claude ako "poradca" pre demo účet – vráti LONG / SHORT / FLAT s odôvodnením.

Prihlásenie: `ant auth login` alebo premenná ANTHROPIC_API_KEY. Model: CLAUDE_MODEL (predvolene claude-opus-5-5).
"""
from __future__ import annotations

import json
import os
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field

from . import indicators as ind
from .strategies import REGISTRY

MODEL = os.getenv("CLAUDE_MODEL", "claude-opus-5-5")
EFFORT = os.getenv("CLAUDE_EFFORT", "medium")
NOT_CONFIGURED = "Claude nie je prihlásený. Spustite `ant auth login` alebo nastavte ANTHROPIC_API_KEY a reštartujte bota."
BETAS = ["server-side-fallback-2026-07-01"]

SYSTEM = (
    "Si kvantitatívny analytik a pomocník pre algoritmické obchodovanie so zlatom (XAU/USD, futures GC). "
    "Odpovedaj po slovensky, vecne a stručne. Bot beží iba na demo (paper) účte. "
    "Pri hodnotení stratégií vždy upozorni na riziká: preučenie (overfitting), náklady, zmenu trhového režimu, "
    "malý počet obchodov a rozdiel medzi backtestom a reálnym obchodovaním. Nedávaj sľuby ziskov."
)

_client = None


def _get_client():
    global _client
    if _client is None:
        import anthropic

        _client = anthropic.Anthropic()
    return _client


def status() -> dict:
    has_env = bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN") or os.getenv("ANTHROPIC_PROFILE"))
    has_profile = os.path.isdir(os.path.expanduser("~/.config/anthropic"))
    return {"configured": has_env or has_profile, "model": MODEL, "effort": EFFORT}


def _text(resp) -> str:
    if getattr(resp, "stop_reason", None) == "refusal":
        return "Claude túto požiadavku odmietol spracovať."
    return "\n".join(b.text for b in resp.content if getattr(b, "type", "") == "text").strip()


def _call(messages: list[dict], max_tokens: int = 16000) -> str:
    import anthropic

    try:
        resp = _get_client().beta.messages.create(
            model=MODEL, max_tokens=max_tokens, system=SYSTEM, messages=messages,
            output_config={"effort": EFFORT}, betas=BETAS, fallbacks="default",
        )
        return _text(resp)
    except anthropic.AuthenticationError as e:
        raise RuntimeError("Claude: neplatné prihlásenie. Spustite `ant auth login` alebo nastavte ANTHROPIC_API_KEY.") from e
    except anthropic.RateLimitError as e:
        raise RuntimeError("Claude: prekročený limit požiadaviek, skúste neskôr.") from e
    except anthropic.APIConnectionError as e:
        raise RuntimeError("Claude: nedá sa pripojiť k API (internet?).") from e
    except anthropic.APIStatusError as e:
        raise RuntimeError(f"Claude API chyba {e.status_code}: {e.message}") from e
    except TypeError as e:  # chýbajúce prihlásenie
        raise RuntimeError(NOT_CONFIGURED) from e


# ---------------------------------------------------------------- kontext z trhu

def market_snapshot(df: pd.DataFrame, interval: str = "1d") -> dict:
    c = df["close"]
    last = float(c.iloc[-1])

    def chg(n):
        return round(float(c.iloc[-1] / c.iloc[-1 - n] - 1), 4) if len(c) > n else None

    signals = {}
    for k, s in REGISTRY.items():
        if k == "ml_gbm":
            continue
        try:
            signals[k] = round(float(s.run(df).iloc[-1]), 2)
        except Exception:  # noqa: BLE001
            pass
    tail = df.tail(30)
    return {
        "interval": interval, "last_time": df.index[-1].isoformat(), "last_close": round(last, 2),
        "change": {"1": chg(1), "5": chg(5), "20": chg(20), "60": chg(60), "250": chg(250)},
        "rsi14": round(float(ind.rsi(c, 14).iloc[-1]), 1),
        "rsi2": round(float(ind.rsi(c, 2).iloc[-1]), 1),
        "atr14_pct": round(float(ind.atr(df, 14).iloc[-1] / last), 4),
        "adx14": round(float(ind.adx(df, 14).iloc[-1]), 1),
        "dist_ema50": round(float(last / ind.ema(c, 50).iloc[-1] - 1), 4) if len(c) > 50 else None,
        "dist_ema200": round(float(last / ind.ema(c, 200).iloc[-1] - 1), 4) if len(c) > 200 else None,
        "high_20": round(float(df["high"].tail(20).max()), 2), "low_20": round(float(df["low"].tail(20).min()), 2),
        "strategy_signals": signals,
        "last_30_bars": [[t.strftime("%Y-%m-%d %H:%M"), round(float(r.open), 2), round(float(r.high), 2),
                          round(float(r.low), 2), round(float(r.close), 2)] for t, r in tail.iterrows()],
    }


def _clean(o):
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, float) and not np.isfinite(o):
        return None
    return o


def _dumps(o) -> str:
    return json.dumps(_clean(o), ensure_ascii=False, default=str)


# ---------------------------------------------------------------- verejné funkcie

def analyze_backtest(result: dict, question: str | None = None) -> str:
    slim = {k: v for k, v in result.items() if k not in ("series", "trades")}
    slim["last_trades"] = result.get("trades", [])[-15:]
    strat = REGISTRY.get(result.get("strategy", ""))
    prompt = (
        f"Stratégia: {strat.name if strat else result.get('strategy')}\n"
        f"Popis: {' '.join((strat.description or '').split()) if strat else ''}\n\n"
        f"Výsledky backtestu (JSON, výnosy ako desatinné čísla):\n{_dumps(slim)}\n\n"
        + (question or "Zhodnoť výsledok: je stratégia lepšia než buy & hold po zohľadnení rizika? "
                       "Aké sú hlavné riziká a známky preučenia? Navrhni 3 konkrétne vylepšenia (parametre, filtre, "
                       "riadenie rizika), ktoré sa dajú v tomto bote otestovať. Max ~250 slov, použi odrážky.")
    )
    return _call([{"role": "user", "content": prompt}])


def chat(messages: list[dict], context: dict | None = None) -> str:
    msgs = [{"role": m["role"], "content": str(m["content"])} for m in messages if m.get("role") in ("user", "assistant")]
    if not msgs or msgs[0]["role"] != "user":
        raise ValueError("Konverzácia musí začínať správou používateľa.")
    if context:
        msgs[0] = {"role": "user", "content": f"Aktuálny kontext z bota (JSON):\n{_dumps(context)}\n\n{msgs[0]['content']}"}
    return _call(msgs)


class TradeSignal(BaseModel):
    action: Literal["LONG", "SHORT", "FLAT"]
    target_exposure: float = Field(description="Cieľová expozícia od -1.0 (plný short) po 1.0 (plný long)")
    confidence: float = Field(description="Istota 0.0 až 1.0")
    reasoning: str = Field(description="Krátke zdôvodnenie po slovensky, max 3 vety")


def trade_signal(df: pd.DataFrame, cfg) -> dict:
    """Claude ako poradca pre demo účet. Výstup je validovaný cez structured outputs."""
    import anthropic

    snap = market_snapshot(df, cfg.interval)
    prompt = (
        f"Rozhodni o pozícii v zlate ({cfg.symbol}, interval {cfg.interval}) pre DEMO účet. "
        f"Max. páka {cfg.max_leverage}, long_only={cfg.long_only}. "
        "Zohľadni trend, momentum, volatilitu a signály kvantitatívnych stratégií (−1 short … +1 long). "
        "Ak nie je jasná výhoda, zvoľ FLAT. Dáta:\n" + _dumps(snap)
    )
    try:
        resp = _get_client().beta.messages.parse(
            model=MODEL, max_tokens=4000, system=SYSTEM, output_format=TradeSignal,
            messages=[{"role": "user", "content": prompt}], output_config={"effort": EFFORT},
            betas=BETAS, fallbacks="default",
        )
    except anthropic.APIError as e:
        raise RuntimeError(f"Claude signál zlyhal: {e}") from e
    except TypeError as e:
        raise RuntimeError(NOT_CONFIGURED) from e
    if resp.stop_reason == "refusal" or resp.parsed_output is None:
        return {"action": "FLAT", "target": 0.0, "confidence": 0.0, "reasoning": "Claude nevrátil platný signál."}
    sig = resp.parsed_output
    t = max(-1.0, min(1.0, float(sig.target_exposure))) * cfg.max_leverage
    if sig.action == "FLAT":
        t = 0.0
    elif sig.action == "LONG":
        t = abs(t)
    else:
        t = -abs(t)
    return {"action": sig.action, "target": t, "confidence": float(sig.confidence), "reasoning": sig.reasoning}
