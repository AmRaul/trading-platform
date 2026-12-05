"""График бота: точки сигналов по всей истории совпадают с тем, что живой бот (evaluate_entry)
решил бы на каждом баре, если бы тот был последней закрытой свечой."""
from pathlib import Path

import numpy as np
import pandas as pd

from app.domain.signals.chart_series import INTERVAL_MS, build_overlay
from app.domain.signals.entry_signal import evaluate_donchian_exit, evaluate_entry
from app.domain.signals.supertrend import supertrend_direction, supertrend_line

FIXTURES = Path(__file__).parent / "fixtures"
FAR_FUTURE = 10 ** 15


def _load(name):
    return pd.read_csv(FIXTURES / name).to_dict("records")


def _closed_by(candles, iv, t_ms):
    return [c for c in candles if c["timestamp"] + iv <= t_ms]


def _runs_start(flags):
    return {i for i, f in enumerate(flags) if f and (i == 0 or not flags[i - 1])}


def test_supertrend_line_matches_direction():
    df = pd.DataFrame(_load("st_sol_15m.csv"))
    trend, line = supertrend_line(df, 10, 3.0)
    assert (trend == supertrend_direction(df, 10, 3.0)).all()
    assert np.isnan(line[:30]).all() and np.isfinite(line[30:]).all()


def test_supertrend_signals_equal_live_evaluation():
    sig, trend = _load("st_sol_15m.csv"), _load("st_sol_4h.csv")
    cfg = {"type": "supertrend", "timeframe": "15", "st_period": 10, "st_mult": 3.0,
           "trend_ema_period": 200, "trend_ema_fast": 50, "trend_timeframe": "240"}
    for side in ("LONG", "SHORT"):
        ov = build_overlay(side, cfg, sig, trend, None, FAR_FUTURE)
        chart = {s["time"] for s in ov["signals"]}
        live = set()
        for i in range(1, len(sig)):
            close_ms = sig[i]["timestamp"] + INTERVAL_MS["15"]
            r = evaluate_entry(side, sig[: i + 1], _closed_by(trend, INTERVAL_MS["240"], close_ms), cfg)
            if r.triggered:
                live.add(sig[i]["timestamp"])
        assert chart == live
    # в фикстуре есть настоящий шорт-сигнал исследования на последнем баре
    assert sig[-1]["timestamp"] in {s["time"] for s in build_overlay("SHORT", cfg, sig, trend, None, FAR_FUTURE)["signals"]}


def test_supertrend_lines_present():
    cfg = {"type": "supertrend", "timeframe": "15", "trend_ema_period": 200, "trend_ema_fast": 50,
           "trend_timeframe": "240"}
    ov = build_overlay("SHORT", cfg, _load("st_sol_15m.csv"), _load("st_sol_4h.csv"), None, FAR_FUTURE)
    ids = {line["id"] for line in ov["lines"]}
    assert {"st_up", "st_down", "trend_ema_slow", "trend_ema_fast"} <= ids


def test_unclosed_bar_has_no_signal():
    sig, trend = _load("st_sol_15m.csv"), _load("st_sol_4h.csv")
    cfg = {"type": "supertrend", "timeframe": "15", "trend_ema_period": 200, "trend_ema_fast": 50,
           "trend_timeframe": "240"}
    now = sig[-1]["timestamp"] + 60_000          # последняя свеча ещё не закрыта
    ov = build_overlay("SHORT", cfg, sig, trend, None, now)
    assert sig[-1]["timestamp"] not in {s["time"] for s in ov["signals"]}


def test_mrc_signals_equal_live_evaluation():
    sig = _load("mrc_btc_15m.csv")
    for side in ("LONG", "SHORT"):
        cfg = {"type": "mrc", "timeframe": "15", "mrc_length": 200, "entry_band": 2}
        ov = build_overlay(side, cfg, sig, None, None, FAR_FUTURE)
        chart = {s["time"] for s in ov["signals"]}
        flags = [evaluate_entry(side, sig[: i + 1], None, cfg).triggered for i in range(len(sig))]
        assert chart == {sig[i]["timestamp"] for i in _runs_start(flags)}


def _synthetic(days=80, seed=1):
    """Дневки и часовики со случайным блужданием (часовики — внутри дневок)."""
    rng = np.random.default_rng(seed)
    hourly, daily = [], []
    price = 100.0
    for d in range(days):
        hs = []
        for h in range(24):
            o = price
            price *= float(np.exp(rng.normal(0, 0.01)))
            hs.append({"timestamp": (d * 24 + h) * 3_600_000, "open": o, "high": max(o, price) * 1.002,
                       "low": min(o, price) * 0.998, "close": price, "volume": 1.0})
        hourly += hs
        daily.append({"timestamp": d * 86_400_000, "open": hs[0]["open"], "high": max(x["high"] for x in hs),
                      "low": min(x["low"] for x in hs), "close": hs[-1]["close"], "volume": 24.0})
    return hourly, daily


def test_donchian_entry_and_exit_equal_live_evaluation():
    hourly, daily = _synthetic()
    for mode in ("channel", "ema"):
        cfg = {"type": "donchian", "timeframe": "60", "donchian_entry_days": 20, "donchian_exit_days": 10,
               "donchian_exit_mode": mode, "exit_ema_period": 5, "atr_stop_mult": 1.5, "atr_period": 14}
        for side in ("LONG", "SHORT"):
            ov = build_overlay(side, cfg, hourly, None, daily, FAR_FUTURE)
            entries = {s["time"] for s in ov["signals"] if s["kind"] == "entry"}
            exits = {s["time"] for s in ov["signals"] if s["kind"] == "exit"}
            ent_flags, ext_flags = [], []
            for i in range(len(hourly)):
                d = _closed_by(daily, INTERVAL_MS["D"], hourly[i]["timestamp"] + INTERVAL_MS["60"])
                ent_flags.append(evaluate_entry(side, hourly[: i + 1], d, cfg).triggered)
                ext_flags.append(evaluate_donchian_exit(side, hourly[: i + 1], d, cfg).triggered)
            assert entries == {hourly[i]["timestamp"] for i in _runs_start(ent_flags)}
            assert exits == {hourly[i]["timestamp"] for i in _runs_start(ext_flags)}
            assert entries, "в синтетике должны быть пробои"


class _FakeMarket:
    def __init__(self, series):
        self.series, self.calls = series, []

    async def get_klines_range(self, symbol, interval, start_ms, end_ms):
        self.calls.append(interval)
        return [c for c in self.series[interval] if start_ms <= c["timestamp"] <= end_ms]


async def test_build_chart_dedupes_overlays_and_notes():
    from app.application.monitoring.bot_chart import build_chart, default_timeframe
    sig, trend = _load("st_sol_15m.csv"), _load("st_sol_4h.csv")
    cfg = {"type": "supertrend", "timeframe": "15", "trend_ema_period": 200, "trend_ema_fast": 50,
           "trend_timeframe": "240"}
    bots = [{"id": 1, "name": "a", "exchange": "paper", "side": "SHORT", "entry_signal": cfg},
            {"id": 2, "name": "b", "exchange": "paper", "side": "SHORT", "entry_signal": dict(cfg)},
            {"id": 3, "name": "m", "exchange": "cryptorg", "side": "SHORT", "entry_signal": None},
            {"id": 4, "name": "d", "exchange": "paper", "side": "LONG", "entry_signal": dict(cfg, timeframe="60")}]
    assert default_timeframe(bots) == "15" and default_timeframe([bots[2]]) == "5"
    market = _FakeMarket({"15": sig, "240": trend})
    to_ms = sig[-1]["timestamp"]
    from_ms = to_ms - 100 * 900_000
    chart = await build_chart(market, "SOLUSDT", "15", from_ms, to_ms, bots, now_ms=FAR_FUTURE)
    assert market.calls.count("240") == 1                      # одинаковые сигналы — один расчёт
    assert len(chart["candles"]) == 101 and chart["candles"][0]["time"] == from_ms // 1000
    b1, b2, b3, b4 = chart["bots"]
    assert b1["overlay"] is b2["overlay"] and b1["overlay"]["lines"]
    assert all(p["time"] >= from_ms // 1000 for line in b1["overlay"]["lines"] for p in line["points"])
    assert sig[-1]["timestamp"] // 1000 in {s["time"] for s in b1["overlay"]["signals"]}
    assert b3["overlay"] is None and "без сигнала" in b3["overlay_note"]
    assert b4["overlay"] is None and "60" in b4["overlay_note"]


async def test_higher_tf_history_is_long_for_every_bot():
    """Donchian (дневки) и Supertrend с EMA200 на дневках на одном графике: дневки грузятся один раз
    и с запасом 1000 свечей — EMA200 второго бота не считается по короткому ряду."""
    from app.application.monitoring.bot_chart import HIGHER_WARMUP, build_chart
    hourly, daily = _synthetic(days=40)
    starts = []

    class M(_FakeMarket):
        async def get_klines_range(self, symbol, interval, start_ms, end_ms):
            if interval == "D":
                starts.append(start_ms)
            return await super().get_klines_range(symbol, interval, start_ms, end_ms)

    don = {"type": "donchian", "timeframe": "60", "donchian_entry_days": 20}
    st = {"type": "supertrend", "timeframe": "60", "trend_ema_period": 200, "trend_timeframe": "D"}
    bots = [{"id": 1, "name": "d", "exchange": "paper", "side": "LONG", "entry_signal": don},
            {"id": 2, "name": "s", "exchange": "paper", "side": "LONG", "entry_signal": st}]
    to_ms = hourly[-1]["timestamp"]
    from_ms = to_ms - 48 * 3_600_000
    await build_chart(M({"60": hourly, "D": daily}), "X", "60", from_ms, to_ms, bots, now_ms=FAR_FUTURE)
    assert len(starts) == 1
    assert starts[0] <= from_ms - 1000 * 3_600_000 - HIGHER_WARMUP * 86_400_000
