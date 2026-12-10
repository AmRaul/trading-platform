"""Индикаторы терминала считаются как в Pine (TradingView): старт EMA/RMA с SMA, stdev по N, RSI через RMA."""
import numpy as np
import pandas as pd
import pytest

from app.domain.indicators.standard import bollinger, compute, ema, rma, rsi


def test_ema_seeds_with_sma():
    x = np.arange(1.0, 7.0)  # 1..6
    out = ema(x, 3)
    assert np.isnan(out[:2]).all()
    assert out[2] == pytest.approx(2.0)          # SMA(1,2,3)
    assert out[3] == pytest.approx(0.5 * 4 + 0.5 * 2)  # alpha = 2/(3+1)
    assert out[4] == pytest.approx(0.5 * 5 + 0.5 * out[3])


def test_rma_alpha_is_one_over_length():
    x = np.array([2.0, 4.0, 6.0, 8.0])
    out = rma(x, 2)
    assert out[1] == pytest.approx(3.0)
    assert out[2] == pytest.approx(0.5 * 6 + 0.5 * 3)


def test_rsi_wilder():
    close = np.array([10, 11, 10, 12, 13, 12, 14], dtype=float)
    out = rsi(close, 3)
    ch = np.diff(close)
    up, dn = np.maximum(ch, 0), np.maximum(-ch, 0)
    au, ad = up[:3].mean(), dn[:3].mean()
    assert out[3] == pytest.approx(100 - 100 / (1 + au / ad))
    au, ad = (au * 2 + up[3]) / 3, (ad * 2 + dn[3]) / 3
    assert out[4] == pytest.approx(100 - 100 / (1 + au / ad))
    assert np.isnan(out[:3]).all()


def test_rsi_only_gains_is_100():
    assert rsi(np.arange(1.0, 30.0), 14)[-1] == 100.0


def test_bollinger_population_stdev():
    x = np.array([1.0, 2.0, 3.0, 4.0])
    basis, up, lo = bollinger(x, 4, 2)
    assert basis[-1] == pytest.approx(2.5)
    assert up[-1] == pytest.approx(2.5 + 2 * np.std(x))  # np.std — делитель N, как ta.stdev


def _df(n=400):
    rng = np.random.default_rng(1)
    c = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))
    return pd.DataFrame({"timestamp": np.arange(n) * 900_000, "open": c, "high": c * 1.005,
                         "low": c * 0.995, "close": c, "volume": rng.uniform(1, 2, n)})


def test_compute_spec_and_panes():
    lines = compute(_df(), "ema:20,bb:20:2,rsi,st:10:3,mrc:200,donchian:20,vwap,atr:14")
    keys = {l["key"] for l in lines}
    assert {"ema:20", "bb:20:2:up", "rsi", "st:10:3:up", "mrc:200:meanline", "donchian:20:hi", "vwap",
            "atr:14"} <= keys
    assert next(l for l in lines if l["key"] == "rsi")["pane"] == "rsi"
    mrc = next(l for l in lines if l["key"] == "mrc:200:meanline")
    assert mrc["points"][0]["time"] == 199 * 900_000  # прогрев: первая точка на 200-м баре


def test_compute_rejects_unknown_and_bad_length():
    with pytest.raises(ValueError):
        compute(_df(), "macd")
    with pytest.raises(ValueError):
        compute(_df(), "ema:0")
