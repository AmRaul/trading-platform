"""Личные потоки Bybit для ботов: закрытие позиции на бирже бот узнаёт сразу, закрывает только после REST."""
import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services import bot_streams as bs
from app.services.strategy import RECONCILE_INTERVAL_SEC, StrategyEngine


def _bot(id=1, exchange="bybit", account=7, symbol="SOLUSDT", side="LONG", **cfg):
    return SimpleNamespace(id=id, exchange=exchange, bybit_account_id=account, account_id=account,
                           symbol=symbol, side=side, config=cfg)


def _engine(bot, is_open=True):
    return SimpleNamespace(bot=bot, bot_id=bot.id, position=SimpleNamespace(is_open=is_open) if is_open is not None else None)


def _streams(engines):
    flagged = []
    return bs.BotStreams(lambda: {e.bot.id: e for e in engines}, flagged.append), flagged


# ---------- разбор событий ----------

def test_flat_sides_one_way_and_hedge():
    assert bs.flat_sides({"size": "0", "positionIdx": 0, "side": ""}) == {"LONG", "SHORT"}
    assert bs.flat_sides({"size": "0", "positionIdx": 1}) == {"LONG"}
    assert bs.flat_sides({"size": "0", "positionIdx": 2}) == {"SHORT"}
    assert bs.flat_sides({"size": "1.5", "positionIdx": 0}) == set()


def test_flat_position_flags_only_matching_open_bots():
    long_ = _engine(_bot(1))
    other_symbol = _engine(_bot(2, symbol="ETHUSDT"))
    other_account = _engine(_bot(3, account=8))
    closed = _engine(_bot(4), is_open=False)
    s, flagged = _streams([long_, other_symbol, other_account, closed])
    s.handle(("bybit", 7), {"topic": "position", "data": [{"symbol": "SOLUSDT", "size": "0", "positionIdx": 0}]})
    assert flagged == [long_]


def test_hedge_flat_short_does_not_touch_long():
    long_ = _engine(_bot(1, side="LONG"))
    s, flagged = _streams([long_])
    s.handle(("bybit", 7), {"topic": "position", "data": [{"symbol": "SOLUSDT", "size": "0", "positionIdx": 2}]})
    assert flagged == []


def test_exit_price_is_vwap_of_closing_fills():
    bot = _bot(side="LONG")
    s, _ = _streams([])
    s.handle(("bybit", 7), {"topic": "execution", "data": [
        {"symbol": "SOLUSDT", "side": "Sell", "execPrice": "100", "execQty": "1", "closedSize": "1", "execType": "Trade"},
        {"symbol": "SOLUSDT", "side": "Sell", "execPrice": "103", "execQty": "2", "closedSize": "2", "execType": "Trade"},
        {"symbol": "SOLUSDT", "side": "Buy", "execPrice": "90", "execQty": "5", "closedSize": "0", "execType": "Trade"},
        {"symbol": "SOLUSDT", "side": "Sell", "execPrice": "1", "execQty": "9", "closedSize": "9", "execType": "Funding"},
    ]})
    assert s.exit_price(bot) == pytest.approx(102.0)
    assert s.exit_price(_bot(side="SHORT")) is None


def test_cryptorg_bot_uses_its_account():
    assert bs.account_key(_bot(exchange="cryptorg", account=3)) == ("cryptorg", 3)
    assert bs.account_key(_bot(exchange="paper")) is None


# ---------- какие счета слушать ----------

async def test_stream_per_account_with_open_position_only():
    started = []

    async def runner(make, on_event, on_live, label, on_message=None):
        started.append(label)
        on_live(True)
        await asyncio.sleep(10)

    engines = [_engine(_bot(1)), _engine(_bot(2)), _engine(_bot(3, account=8), is_open=None),
               _engine(_bot(4, account=9, bot_type="straddle"))]
    s = bs.BotStreams(lambda: {e.bot.id: e for e in engines}, lambda e: None, runner=runner)
    s._protocol = AsyncMock(return_value=lambda: None)
    await s.sync()
    await asyncio.sleep(0)
    assert started == ["bot:bybit:7"] and s.live(_bot(1))

    engines[0].position.is_open = engines[1].position.is_open = False   # позиции закрылись
    await s.sync()
    assert not s.live(_bot(1)) and s._tasks == {}
    await s.stop()


async def test_account_without_key_gets_no_stream():
    s = bs.BotStreams(lambda: {1: _engine(_bot(exchange="cryptorg"))}, lambda e: None, runner=AsyncMock())
    s._protocol = AsyncMock(return_value=None)
    await s.sync()
    assert s._tasks == {}


# ---------- движок ----------

def _real_engine(size, since_reconcile=1000):
    e = StrategyEngine.__new__(StrategyEngine)
    e.bot_id, e.bot = 1, _bot()
    e._executor = MagicMock(get_open_position_size=AsyncMock(return_value=size))
    e._last_reconcile = time.time() - since_reconcile
    e._close_position = AsyncMock()
    return e


async def test_flat_hint_closes_at_exchange_fill_price(monkeypatch):
    monkeypatch.setattr(bs.bot_streams, "exit_price", lambda bot: 101.5)
    e = _real_engine(0.0, since_reconcile=10)          # плановая сверка ещё не скоро
    assert await e._reconcile_with_exchange(100.0) is False
    e.exchange_reports_flat()
    assert await e._reconcile_with_exchange(100.0) is True
    e._close_position.assert_awaited_once_with(101.5, "EXCHANGE_CLOSED", send_to_exchange=False)


async def test_flat_hint_without_rest_confirmation_does_nothing():
    e = _real_engine(2.0, since_reconcile=10)          # REST: позиция на месте — поток ошибся
    e.exchange_reports_flat()
    assert await e._reconcile_with_exchange(100.0) is False
    e._close_position.assert_not_called()
    assert e._flat_hint is False


async def test_flat_hint_waits_after_own_operation():
    e = _real_engine(0.0, since_reconcile=1)           # только что свой ордер — REST мог не догнать
    e.exchange_reports_flat()
    assert await e._reconcile_with_exchange(100.0) is False
    e._executor.get_open_position_size.assert_not_called()
    assert e._flat_hint is True                        # сигнал не потерян — проверим через пару секунд


async def test_live_stream_makes_planned_reconcile_rarer(monkeypatch):
    e = _real_engine(1.0, since_reconcile=RECONCILE_INTERVAL_SEC + 1)
    monkeypatch.setattr(bs.bot_streams, "live", lambda bot: True)
    assert await e._reconcile_with_exchange(100.0) is False
    e._executor.get_open_position_size.assert_not_called()
    monkeypatch.setattr(bs.bot_streams, "live", lambda bot: False)
    await e._reconcile_with_exchange(100.0)
    e._executor.get_open_position_size.assert_awaited_once()
