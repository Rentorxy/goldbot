import numpy as np
import pandas as pd
import pytest

from goldbot import backtest as bt
from goldbot import data
from goldbot.paper import Account, PaperConfig
from goldbot.strategies import REGISTRY


@pytest.fixture(scope="module")
def df():
    return data.synthetic(n=1500, seed=1)


@pytest.mark.parametrize("key", [k for k in REGISTRY if k != "ml_gbm"])
def test_strategies_bounded(df, key):
    pos = REGISTRY[key].run(df)
    assert len(pos) == len(df)
    assert pos.between(-1, 1).all()


@pytest.mark.parametrize("key", [k for k in REGISTRY if k != "ml_gbm"])
def test_no_lookahead(df, key):
    """Signál v čase t sa nesmie zmeniť, keď pridáme budúce dáta."""
    full = REGISTRY[key].run(df)
    cut = REGISTRY[key].run(df.iloc[:1000])
    pd.testing.assert_series_equal(full.iloc[:1000], cut, check_names=False)


def test_ml_no_lookahead(df):
    full = REGISTRY["ml_gbm"].run(df)
    cut = REGISTRY["ml_gbm"].run(df.iloc[:1100])
    pd.testing.assert_series_equal(full.iloc[:1100], cut, check_names=False)


def test_buy_and_hold_matches_benchmark(df):
    s = bt.Settings(commission_bps=0, slippage_bps=0)
    sim = bt.simulate(df, pd.Series(1.0, index=df.index), s)
    # pozícia sa uplatní od 2. baru → rovnaké ako benchmark od 2. baru
    exp = df["close"].iloc[-1] / df["close"].iloc[0]
    assert sim["equity"].iloc[-1] / s.initial_capital == pytest.approx(exp, rel=1e-9)


def test_costs_reduce_return(df):
    a = bt.run_backtest(df, "tsmom", settings={"commission_bps": 0, "slippage_bps": 0})
    b = bt.run_backtest(df, "tsmom", settings={"commission_bps": 5, "slippage_bps": 5})
    assert b["metrics"]["total_return"] < a["metrics"]["total_return"]


def test_walk_forward(df):
    r = bt.walk_forward(df, "donchian", train_bars=500, test_bars=250)
    assert r["windows"] and len(r["series"]["equity"]) == len(df) - 500


def test_account_long_short_pnl():
    cfg = PaperConfig(commission_bps=0, slippage_bps=0)
    a = Account(cash=10_000)
    a.fill(2, 2000, cfg, "buy", "t")
    a.fill(-2, 2100, cfg, "sell", "t")
    assert a.realized_pnl == pytest.approx(200)
    assert a.equity(2100) == pytest.approx(10_200)
    a.fill(-1, 2100, cfg, "short", "t")
    a.fill(1, 2000, cfg, "cover", "t")
    assert a.realized_pnl == pytest.approx(300)
    assert a.units == 0
