"""Donchian 20/10: вход по пробою максимума 20 дневок, выход по пробою минимума 10 дневок —
как research/long_trend_classic.py V2 (сверка на истории — research/verify_donchian_live.py)."""
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.domain.signals.entry_signal import (
    evaluate_donchian_entry, evaluate_donchian_exit, evaluate_entry, has_signal_exit,
)
from app.application.signals.check_entry_signal import CheckEntrySignalUseCase
from app.schemas.bot import EntrySignalConfig, StrategyConfig

CFG = {"type": "donchian", "timeframe": "60", "donchian_entry_days": 20, "donchian_exit_days": 10}
DAY = 86_400_000


def _days(highs, lows=None):
    lows = lows or [h - 10 for h in highs]
    return [{"timestamp": i * DAY, "open": h - 5, "high": h, "low": l, "close": h - 5, "volume": 1.0}
            for i, (h, l) in enumerate(zip(highs, lows))]


def _hour(close):
    return [{"timestamp": 0, "open": close, "high": close, "low": close, "close": close, "volume": 1.0}]


def test_entry_above_20_day_high():
    daily = _days([100.0] * 19 + [120.0] + [110.0] * 5)  # максимум последних 20 — 120
    assert evaluate_donchian_entry("LONG", _hour(121), daily, CFG).triggered
    r = evaluate_donchian_entry("LONG", _hour(120), daily, CFG)
    assert not r.triggered and r.trend_ema == 120  # нужно строго выше


def test_entry_window_is_last_20_days_only():
    daily = _days([200.0] + [100.0] * 20)  # 200 был 21 день назад — вне окна
    assert evaluate_donchian_entry("LONG", _hour(101), daily, CFG).triggered


def test_exit_below_10_day_low():
    daily = _days([100.0] * 30, lows=[50.0] * 20 + [80.0] * 10)  # минимум последних 10 — 80
    assert evaluate_donchian_exit("LONG", _hour(79.9), daily, CFG).triggered
    assert not evaluate_donchian_exit("LONG", _hour(80), daily, CFG).triggered


def test_short_mirror():
    daily = _days([100.0] * 25, lows=[90.0] * 25)
    assert evaluate_donchian_entry("SHORT", _hour(89), daily, CFG).triggered
    assert evaluate_donchian_exit("SHORT", _hour(101), daily, CFG).triggered


def test_not_enough_days():
    r = evaluate_donchian_entry("LONG", _hour(1000), _days([100.0] * 5), CFG)
    assert not r.triggered and "мало" in r.reason


def test_dispatch_and_exit_flag():
    daily = _days([100.0] * 25)
    assert evaluate_entry("LONG", _hour(101), daily, CFG).triggered
    assert has_signal_exit(CFG) and not has_signal_exit({"type": "mrc"}) and not has_signal_exit(None)


def test_schema_accepts_donchian_without_trend_filter():
    cfg = StrategyConfig(bot_type="pyramiding", order_count=1, entry_size_usdt=1000, step_percent=1.0,
                         sl_initial=None, use_trailing=False, tp_percent=100,
                         entry_signal=EntrySignalConfig(**CFG, trend_ema_period=None))
    assert cfg.entry_signal.type == "donchian" and cfg.entry_signal.donchian_exit_days == 10


@pytest.mark.asyncio
async def test_use_case_reads_closed_daily_candles():
    now = 30 * DAY + 3_600_000 + 5_000  # 01:00:05 UTC 31-го дня: последняя дневка ещё не закрыта
    daily = _days([100.0] * 31)  # 31-я (индекс 30) открыта в now-1ч — отбрасывается
    daily[30]["high"] = 1000.0
    hours = [{"timestamp": now - 5_000 - 3_600_000, "open": 101, "high": 101, "low": 101, "close": 101, "volume": 1}]
    md = MagicMock()
    md.get_klines = AsyncMock(side_effect=lambda s, tf, n: daily if tf == "D" else hours)
    uc = CheckEntrySignalUseCase(md)
    r = await uc.execute("BTCUSDT", "LONG", CFG, now)
    assert r.triggered  # открытая дневка с high 1000 в канал не попала
    x = await uc.execute_exit("BTCUSDT", "LONG", CFG, now)
    assert not x.triggered


# Канал по свечам сигнального ТФ + фильтр EMA200 дневок + выход на закрытии дневки
# (research/btc_search3.py: ema200d + dc20_4h + выход ema20d; сверка — research/verify_btc_donchian4h_live.py)
CFG4H = {"type": "donchian", "timeframe": "240", "donchian_entry_days": 20, "donchian_channel": "signal",
         "donchian_trend_filter": True, "trend_ema_period": 200, "donchian_exit_mode": "ema",
         "exit_ema_period": 20, "exit_timeframe": "D"}
H4 = 14_400_000


def _bars(highs, iv=H4):
    return [{"timestamp": i * iv, "open": h - 5, "high": h, "low": h - 10, "close": h - 5, "volume": 1.0}
            for i, h in enumerate(highs)]


def test_signal_channel_uses_previous_signal_candles():
    daily = _days([100.0] * 250)  # close 95, EMA200 = 95 → для фильтра нужен close выше
    daily[-1]["close"] = 99.0
    bars = _bars([300.0] + [110.0] * 20 + [0.0])  # 300 — 21 свеча назад, вне окна
    bars[-1].update(close=111.0, high=111.0)
    r = evaluate_donchian_entry("LONG", bars, daily, CFG4H)
    assert r.triggered and r.trend_ema == 110 and r.trend_ok
    bars[-1]["close"] = 110.0
    assert not evaluate_donchian_entry("LONG", bars, daily, CFG4H).triggered  # строго выше


def test_signal_channel_blocked_by_daily_ema200():
    daily = _days([100.0] * 250)
    daily[-1]["close"] = 50.0  # дневка закрылась ниже EMA200
    bars = _bars([110.0] * 20 + [0.0])
    bars[-1].update(close=111.0, high=111.0)
    r = evaluate_donchian_entry("LONG", bars, daily, CFG4H)
    assert not r.triggered and r.trend_ok is False and "тренд" in r.reason


def test_trend_filter_off_by_default_for_old_presets():
    daily = _days([100.0] * 25)
    daily[-1]["close"] = 1.0  # был бы ниже любой EMA — старый пресет фильтр не применяет
    assert evaluate_donchian_entry("LONG", _hour(101), daily, {**CFG, "trend_ema_period": 200}).triggered


@pytest.mark.asyncio
async def test_exit_checked_on_daily_close():
    now = 260 * DAY + 5_000
    daily = _days([100.0] * 260)  # close 95 → EMA20 = 95
    daily[-1]["close"] = 90.0     # последняя закрытая дневка ниже EMA20
    bars4h = [{"timestamp": now - 5_000 - H4, "open": 99, "high": 99, "low": 99, "close": 99, "volume": 1}]
    md = MagicMock()
    md.get_klines = AsyncMock(side_effect=lambda s, tf, n: daily if tf == "D" else bars4h)
    uc = CheckEntrySignalUseCase(md)
    x = await uc.execute_exit("BTCUSDT", "LONG", CFG4H, now)
    assert x.triggered and x.trend_close == 90.0  # решает close дневки, а не 4h-свечи
    assert {c.args[1] for c in md.get_klines.call_args_list} == {"D"}
    assert CheckEntrySignalUseCase.exit_timeframe(CFG4H) == "D"
    assert CheckEntrySignalUseCase.exit_timeframe(CFG) == "60"


def test_schema_accepts_signal_channel():
    cfg = EntrySignalConfig(**CFG4H)
    assert cfg.donchian_channel == "signal" and cfg.exit_timeframe == "D" and cfg.donchian_trend_filter
    old = EntrySignalConfig(**CFG)
    assert old.donchian_channel == "daily" and old.exit_timeframe is None and not old.donchian_trend_filter
