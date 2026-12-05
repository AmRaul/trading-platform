"""Donchian «один вход» (research/donchian_single_entry.py, T3): выход по EMA20 дневок,
стоп 1.5 ATR14 дневок от входа, объём из риска — сигнал, расчёт размера и вход через движок."""
from unittest.mock import AsyncMock, MagicMock

import pandas as pd
import pytest

from app.domain.signals.entry_signal import atr_pct, evaluate_donchian_entry, evaluate_donchian_exit
from app.domain.trading.atr_sizing import atr_entry_sizing
from app.schemas.bot import StrategyConfig
from app.services.strategy import BotState
from tests.conftest import make_mock_bot
from tests.test_strategy_engine import ENTRY_PRICE, _make_engine

DAY = 86_400_000
SIG = {"type": "donchian", "timeframe": "60", "donchian_entry_days": 20, "donchian_exit_days": 10,
       "donchian_exit_mode": "ema", "exit_ema_period": 20, "atr_stop_mult": 1.5, "atr_period": 14,
       "risk_per_trade_usdt": 60.0, "trend_ema_period": None}


def _days(closes, spread=2.0):
    return [{"timestamp": i * DAY, "open": c, "high": c + spread, "low": c - spread, "close": c, "volume": 1.0}
            for i, c in enumerate(closes)]


def _hour(close):
    return [{"timestamp": 0, "open": close, "high": close, "low": close, "close": close, "volume": 1.0}]


def test_atr_matches_research_formula():
    closes = [100 + (i % 7) * 3 - i * 0.5 for i in range(40)]
    daily = _days(closes, spread=4.0)
    d = pd.DataFrame(daily)
    tr = pd.concat([d.high - d.low, (d.high - d.close.shift()).abs(), (d.low - d.close.shift()).abs()], axis=1).max(axis=1)
    expected = float((tr / d.close).rolling(14).mean().iloc[-1] * 100)  # как в donchian_single_entry.prep
    assert atr_pct(daily, 14) == pytest.approx(expected)
    assert atr_pct(daily[:10], 14) is None


def test_exit_below_ema20_of_closed_days():
    daily = _days([100.0] * 60)
    ema = 100.0
    assert evaluate_donchian_exit("LONG", _hour(99.9), daily, SIG).triggered
    r = evaluate_donchian_exit("LONG", _hour(100.1), daily, SIG)
    assert not r.triggered and r.trend_ema == pytest.approx(ema)
    # канал 10 дней по-прежнему работает, если режим не ema
    assert not evaluate_donchian_exit("LONG", _hour(99.9), daily, {**SIG, "donchian_exit_mode": "channel"}).triggered


def test_entry_carries_atr_only_when_stop_enabled():
    daily = _days([100.0] * 30)
    r = evaluate_donchian_entry("LONG", _hour(103), daily, SIG)
    assert r.triggered and r.atr_pct == pytest.approx(4.0, rel=1e-6)  # TR = 4, close = 100
    plain = evaluate_donchian_entry("LONG", _hour(103), daily, {k: v for k, v in SIG.items() if k != "atr_stop_mult"})
    assert plain.triggered and plain.atr_pct is None


def test_sizing_from_risk_with_cap():
    cfg = {"entry_size_usdt": 3000.0, "entry_signal": SIG}
    s = atr_entry_sizing(cfg, 4.0)  # стоп 6% → 60 / 0.06 = 1000
    assert s == {"size_usdt": 1000.0, "sl_percent": 6.0}
    s = atr_entry_sizing(cfg, 0.5)  # стоп 0.75% → 8000, потолок 3000
    assert s["size_usdt"] == 3000.0
    assert atr_entry_sizing(cfg, None) == "нет ATR для стопа — вход пропущен"
    assert atr_entry_sizing({"entry_size_usdt": 100, "entry_signal": {"type": "donchian"}}, 4.0) == {}


def test_schema_accepts_new_fields_and_defaults_keep_old_bots():
    cfg = StrategyConfig(bot_type="pyramiding", order_count=1, entry_size_usdt=3000, step_percent=1.0,
                         pyramiding_multiplier=1.0, sl_initial=None, use_trailing=False, tp_percent=100,
                         entry_signal=SIG)
    assert cfg.entry_signal.donchian_exit_mode == "ema" and cfg.entry_signal.atr_stop_mult == 1.5
    old = StrategyConfig(entry_signal={"type": "donchian"})
    assert old.entry_signal.donchian_exit_mode == "channel" and old.entry_signal.atr_stop_mult is None


@pytest.mark.asyncio
async def test_signal_entry_opens_with_atr_stop_and_risk_size():
    cfg = {"bot_type": "pyramiding", "order_count": 1, "entry_size_usdt": 3000.0, "step_percent": 1.0,
           "leverage": 2, "pyramiding_multiplier": 1.0, "sl_initial": None, "sl_breakeven_on_order2": False,
           "use_trailing": False, "tp_percent": 100.0, "cycle": True, "entry_signal": SIG}
    bot = make_mock_bot(config=cfg, state="SIGNAL")
    db = AsyncMock()
    db.add = MagicMock()
    db.flush = AsyncMock()
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    engine, executor, _, _ = _make_engine(bot, None, db)

    result = await engine.signal_entry(atr_pct=4.0)

    assert result["success"] is True, result
    assert result["size"] == pytest.approx(1000.0)
    assert result["sl"] == pytest.approx(ENTRY_PRICE * 0.94)
    assert executor.open_position.call_args.kwargs["sl_percent"] == pytest.approx(6.0)
    assert executor.open_position.call_args.kwargs["order_volume_usdt"] == pytest.approx(1000.0)
    assert engine.current_state == BotState.PYRAMIDING

    # тик выше входа стоп не трогает (sl_initial = None, трейлинга нет), ниже стопа — закрывает
    await engine.on_price_update(ENTRY_PRICE * 1.05)
    assert engine.position.current_sl == pytest.approx(ENTRY_PRICE * 0.94)


@pytest.mark.asyncio
async def test_signal_entry_refuses_without_atr():
    cfg = {"bot_type": "pyramiding", "order_count": 1, "entry_size_usdt": 3000.0, "step_percent": 1.0,
           "leverage": 2, "pyramiding_multiplier": 1.0, "sl_initial": None, "use_trailing": False,
           "tp_percent": 100.0, "entry_signal": SIG}
    bot = make_mock_bot(config=cfg, state="SIGNAL")
    engine, executor, _, _ = _make_engine(bot, None, AsyncMock())
    result = await engine.signal_entry(atr_pct=None)
    assert result["success"] is False and "ATR" in result["error"]
    executor.open_position.assert_not_called()
    assert engine.current_state == BotState.SIGNAL


def _atr_cfg(**over):
    cfg = {"bot_type": "pyramiding", "order_count": 1, "entry_size_usdt": 3000.0, "step_percent": 1.0,
           "leverage": 2, "pyramiding_multiplier": 1.0, "sl_initial": None, "sl_breakeven_on_order2": False,
           "use_trailing": False, "tp_percent": 100.0, "cycle": True, "entry_signal": SIG}
    cfg.update(over)
    return cfg


def _db():
    db = AsyncMock()
    db.add = MagicMock()
    db.flush = AsyncMock()
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    return db


@pytest.mark.asyncio
@pytest.mark.parametrize("side,sl,price", [("SHORT", 106.0, 97.0), ("LONG", 94.0, 103.0)])
async def test_tick_keeps_atr_stop(monkeypatch, side, sl, price):
    """Стоп от ATR задан на входе, калькулятор отдаёт «стопа нет» (0): тик не должен его стереть.
    Для SHORT сравнение «0 ниже стопа — лучше» раньше обнуляло стоп на первом тике."""
    from app.application.trading import handle_price_update as hpu
    from app.domain.trading.entities import OrderInfo
    from app.domain.trading.position_calculator import PositionCalculator
    monkeypatch.setattr(hpu, "set_position_state", AsyncMock())
    calc = PositionCalculator(_atr_cfg())
    calc.add_order(OrderInfo(1, 100.0, 1000.0))
    bot = make_mock_bot(config=_atr_cfg(), side=side)
    pos = MagicMock(average_price=100.0, total_size=1000.0, current_sl=sl, trailing_enabled=False, order_count=1)
    pub = MagicMock(publish=AsyncMock())
    await hpu.HandlePriceUpdateUseCase(pub).execute(bot, pos, calc, price)
    assert pos.current_sl == pytest.approx(sl)


@pytest.mark.asyncio
async def test_manual_and_limit_entry_refused_for_atr_bot():
    bot = make_mock_bot(config=_atr_cfg(), state="IDLE")
    engine, executor, _, _ = _make_engine(bot, None, _db())
    r = await engine.manual_entry()
    assert r["success"] is False and "ATR" in r["error"]
    executor.open_position.assert_not_called()
    r = await engine.set_limit_entry.__wrapped__(engine, ENTRY_PRICE * 0.99) \
        if hasattr(engine.set_limit_entry, "__wrapped__") else await engine.set_limit_entry(ENTRY_PRICE * 0.99)
    assert r["success"] is False and "ATR" in r["error"]


@pytest.mark.asyncio
async def test_manual_entry_without_atr_stop_unchanged():
    bot = make_mock_bot(config=_atr_cfg(entry_signal=dict(SIG, atr_stop_mult=None), sl_initial=2.0), state="IDLE")
    engine, executor, _, _ = _make_engine(bot, None, _db())
    r = await engine.manual_entry()
    assert r["success"] is True, r
    executor.open_position.assert_called_once()


def test_exchange_stop_kept_from_entry_price():
    """Выключение трейлинга у позиции со стопом от ATR: пресет стопа не даёт (None) — на биржу уходит
    текущий стоп позиции в % от средней, а не None (None на Cryptorg = стоп выключен)."""
    from app.domain.trading.entities import OrderInfo
    from app.domain.trading.position_calculator import PositionCalculator
    calc = PositionCalculator(_atr_cfg())
    calc.add_order(OrderInfo(1, 100.0, 1000.0))
    assert calc.exchange_sl_percent("LONG") is None
    assert PositionCalculator.sl_percent_from_price("LONG", 100.0, 94.0) == pytest.approx(6.0)
    assert PositionCalculator.sl_percent_from_price("SHORT", 100.0, 106.0) == pytest.approx(6.0)
    assert PositionCalculator.sl_percent_from_price("LONG", 100.0, 0.0) is None
