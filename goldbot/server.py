"""FastAPI server: REST API + webové rozhranie. Spustenie: `python -m goldbot` → http://127.0.0.1:8000"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import backtest as bt
from . import claude_ai
from . import data as data_mod
from . import settings as settings_mod
from .claude_ai import _clean
from .brokers import BROKERS, BrokerError, get_broker
from .paper import PaperTrader
from .strategies import REGISTRY, describe

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
WEB = Path(__file__).resolve().parent.parent / "web"

trader = PaperTrader(advisor=claude_ai.trade_signal)
LAST: dict = {}  # posledný výsledok backtestu (pre Claude analýzu)


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    await trader.stop()


app = FastAPI(title="GoldBot", version="0.1.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=WEB), name="static")


class DataReq(BaseModel):
    symbol: str = "GC=F"
    interval: str = "1d"
    start: str | None = None
    end: str | None = None


class BacktestReq(DataReq):
    strategy: str = "ensemble"
    params: dict = Field(default_factory=dict)
    settings: dict = Field(default_factory=dict)


class WalkForwardReq(BacktestReq):
    train_bars: int = 756
    test_bars: int = 252
    objective: str = "sharpe"


class ChatReq(BaseModel):
    messages: list[dict]
    include_context: bool = True
    symbol: str = "GC=F"
    interval: str = "1d"


class AnalyzeReq(BaseModel):
    question: str | None = None


def _load(r: DataReq):
    try:
        return data_mod.load(r.symbol, r.interval, r.start, r.end)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, str(e)) from e


def _check_strategy(key: str):
    if key not in REGISTRY:
        raise HTTPException(400, f"Neznáma stratégia: {key}")


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


@app.get("/api/meta")
def meta():
    return {"symbols": data_mod.SYMBOLS, "intervals": list(data_mod.INTERVAL_PERIOD), "strategies": describe(),
            "claude": claude_ai.status(), "demo_only": True, "brokers": BROKERS}


@app.get("/api/prices")
def prices(symbol: str = "GC=F", interval: str = "1d", start: str | None = None, limit: int = 3000):
    df, src = _load(DataReq(symbol=symbol, interval=interval, start=start))
    df = df.tail(limit)
    return {"source": src, "symbol": symbol, "interval": interval,
            "bars": [{"time": int(t.timestamp()), "open": round(r.open, 2), "high": round(r.high, 2),
                      "low": round(r.low, 2), "close": round(r.close, 2)} for t, r in df.iterrows()]}


@app.post("/api/backtest")
def backtest(r: BacktestReq):
    _check_strategy(r.strategy)
    df, src = _load(r)
    if len(df) < 100:
        raise HTTPException(400, "Príliš málo dát (menej ako 100 barov).")
    res = bt.run_backtest(df, r.strategy, r.params, {**r.settings, "interval": r.interval})
    res.update(source=src, symbol=r.symbol, interval=r.interval)
    LAST.clear()
    LAST.update(res)
    return _clean(res)


@app.post("/api/compare")
def compare(r: BacktestReq):
    df, src = _load(r)
    return _clean({"source": src, "results": bt.compare_all(df, {**r.settings, "interval": r.interval})})


@app.post("/api/walkforward")
def walkforward(r: WalkForwardReq):
    _check_strategy(r.strategy)
    df, src = _load(r)
    try:
        res = bt.walk_forward(df, r.strategy, {**r.settings, "interval": r.interval}, r.train_bars, r.test_bars, r.objective)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    res["source"] = src
    return _clean(res)


# ---------------------------------------------------------------- paper trading

@app.get("/api/paper/status")
def paper_status():
    return _clean(trader.status())


@app.post("/api/paper/config")
def paper_config(cfg: dict):
    if cfg.get("strategy") not in (*REGISTRY, "claude", None):
        raise HTTPException(400, "Neznáma stratégia")
    if cfg.get("broker") not in (*BROKERS, None):
        raise HTTPException(400, "Neznámy broker")
    trader.configure(cfg)
    return _clean(trader.status())


@app.post("/api/paper/start")
async def paper_start():
    await trader.start()
    return _clean(trader.status())


@app.post("/api/paper/stop")
async def paper_stop():
    await trader.stop()
    return _clean(trader.status())


@app.post("/api/paper/reset")
async def paper_reset(cfg: dict | None = None):
    await trader.stop()
    trader.reset(cfg)
    return _clean(trader.status())


@app.post("/api/paper/step")
def paper_step():
    try:
        return _clean(trader.step())
    except BrokerError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


# ---------------------------------------------------------------- nastavenia (.env)

def _local_only(request: Request):
    if request.client and request.client.host not in ("127.0.0.1", "::1", "localhost", "testclient"):
        raise HTTPException(403, "Nastavenia sa dajú meniť iba z tohto počítača.")


@app.get("/api/settings")
def get_settings(request: Request):
    _local_only(request)
    return {"fields": settings_mod.public_view(), "path": str(settings_mod.ENV_PATH)}


@app.post("/api/settings")
def save_settings(values: dict, request: Request):
    _local_only(request)
    settings_mod.save({k: v for k, v in values.items() if isinstance(v, (str, int, float))})
    claude_ai._client = None
    claude_ai.MODEL = settings_mod.os.environ.get("CLAUDE_MODEL", claude_ai.MODEL)
    trader._broker, trader.broker_state = None, {}
    return {"fields": settings_mod.public_view(), "claude": claude_ai.status()}


# ---------------------------------------------------------------- broker (RoboForex demo)

class BrokerReq(BaseModel):
    broker: str = "rstockstrader"
    query: str = "XAU"


def _broker_for(name: str):
    if trader.cfg.broker == name and trader._broker is not None:
        return trader._broker
    b = get_broker(name)
    if b is None:
        raise HTTPException(400, "Vyberte brokera (RoboForex).")
    b.connect()
    return b


@app.post("/api/broker/test")
def broker_test(r: BrokerReq):
    """Overí pripojenie a že ide o DEMO účet. Nič neobchoduje."""
    try:
        return _clean(_broker_for(r.broker).describe())
    except BrokerError as e:
        raise HTTPException(400, str(e)) from e


@app.post("/api/broker/instruments")
def broker_instruments(r: BrokerReq):
    try:
        b = _broker_for(r.broker)
        if not hasattr(b, "search_instruments"):
            raise HTTPException(400, "Vyhľadávanie nástrojov podporuje iba R StocksTrader. V MT5 pozrite Market Watch.")
        return {"items": b.search_instruments(r.query)}
    except BrokerError as e:
        raise HTTPException(400, str(e)) from e


@app.post("/api/broker/close_all")
def broker_close_all(r: BrokerReq):
    """Zatvorí pozície bota v zlate na DEMO účte."""
    try:
        return {"closed": _clean(_broker_for(r.broker).close_all())}
    except BrokerError as e:
        raise HTTPException(400, str(e)) from e


# ---------------------------------------------------------------- Claude AI

@app.get("/api/claude/status")
def claude_status():
    return claude_ai.status()


@app.post("/api/claude/analyze")
def claude_analyze(r: AnalyzeReq):
    if not LAST:
        raise HTTPException(400, "Najprv spustite backtest.")
    try:
        return {"text": claude_ai.analyze_backtest(_clean(LAST), r.question)}
    except RuntimeError as e:
        raise HTTPException(502, str(e)) from e


@app.post("/api/claude/chat")
def claude_chat(r: ChatReq):
    ctx = None
    if r.include_context:
        try:
            df, _ = data_mod.load(r.symbol, r.interval)
            ctx = {"market": claude_ai.market_snapshot(df, r.interval),
                   "last_backtest": {k: v for k, v in LAST.items() if k not in ("series", "trades")} or None,
                   "paper_account": {k: v for k, v in trader.status().items() if k in ("account", "config", "last_signal")}}
        except Exception:  # noqa: BLE001
            ctx = None
    try:
        return {"text": claude_ai.chat(r.messages, ctx)}
    except (RuntimeError, ValueError) as e:
        raise HTTPException(502, str(e)) from e


@app.post("/api/claude/signal")
def claude_signal(r: DataReq):
    df, _ = _load(r)
    try:
        from .paper import PaperConfig
        return claude_ai.trade_signal(df, PaperConfig(symbol=r.symbol, interval=r.interval))
    except RuntimeError as e:
        raise HTTPException(502, str(e)) from e
