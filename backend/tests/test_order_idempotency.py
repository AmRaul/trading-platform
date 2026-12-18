"""Биржа не ответила на ордер: без дубля входа и добора (application/trading/order_keys.py).

Исполнитель (Bybit, Bitget) ищет ордер по ключу, а не шлёт его снова; исход неизвестен —
ключ сохраняется, и следующая попытка сначала проверяет тот ордер."""
import time
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import ccxt.async_support as ccxt
import pytest
import requests
from pybit.exceptions import InvalidRequestError

import app.adapters.bitget_executor as be
import app.adapters.bybit_executor as bx
from app.adapters.bitget_executor import BitgetExecutorAdapter
from app.adapters.bybit_executor import BybitExecutorAdapter
from app.application.trading import order_keys
from app.services.strategy import ADD_RETRY_SEC, ENTRY_RETRY_SEC, BotState
from tests.conftest import BASE_CONFIG, make_mock_bot
from tests.test_bitget_terminal import _client
from tests.test_strategy_engine import ENTRY_PRICE, _make_engine, _make_engine_after_entry


@pytest.fixture(autouse=True)
def _no_pause(monkeypatch):
    monkeypatch.setattr(bx, "LOOKUP_PAUSE_SEC", 0)
    monkeypatch.setattr(be, "LOOKUP_PAUSE_SEC", 0)
    monkeypatch.setattr(be, "AVG_PRICE_PAUSE_SEC", 0)


# ---------- Bybit ----------

def _bybit():
    ex = BybitExecutorAdapter.__new__(BybitExecutorAdapter)
    ex._testnet, ex._hedge = False, True
    c = MagicMock()
    c.get_tickers.return_value = {"retCode": 0, "result": {"list": [{"lastPrice": "100"}]}}
    c.set_leverage.return_value = {"retCode": 0}
    c.switch_position_mode.return_value = {"retCode": 0}
    c.place_order.return_value = {"retCode": 0, "result": {"orderId": "o1"}}
    c.get_positions.return_value = {"retCode": 0, "result": {"list": [
        {"avgPrice": "100", "size": "1", "side": "Buy", "positionIdx": 1}]}}
    c.set_trading_stop.return_value = {"retCode": 0}
    c.get_open_orders.return_value = {"retCode": 0, "result": {"list": []}}
    c.get_order_history.return_value = {"retCode": 0, "result": {"list": []}}
    ex._client = c
    BybitExecutorAdapter._instruments["main:SOLUSDT"] = (Decimal("0.1"), Decimal("0.1"), Decimal("0.01"))
    return ex, c


FILLED = {"orderId": "o7", "orderStatus": "Filled", "cumExecQty": "0.5", "avgPrice": "101.5"}


@pytest.mark.asyncio
async def test_bybit_sends_order_link_id():
    ex, c = _bybit()
    res = await ex.add_to_position("SOLUSDT", "long", 50, client_id="kb1p2n2xabc")
    assert res["success"] and c.place_order.call_args.kwargs["orderLinkId"] == "kb1p2n2xabc"
    c.get_order_history.assert_not_called()  # ответ есть — искать нечего


@pytest.mark.asyncio
async def test_bybit_timeout_but_filled_is_success_without_resend():
    ex, c = _bybit()
    c.place_order.side_effect = requests.exceptions.ReadTimeout("read timed out")
    c.get_order_history.return_value = {"retCode": 0, "result": {"list": [FILLED]}}
    res = await ex.add_to_position("SOLUSDT", "long", 50, client_id="k1")
    assert res["success"] and res["orderId"] == "o7" and res["fill_price"] == 101.5
    assert c.place_order.call_count == 1
    assert c.get_order_history.call_args.kwargs["orderLinkId"] == "k1"


@pytest.mark.asyncio
async def test_bybit_timeout_not_found_is_uncertain():
    ex, c = _bybit()
    c.place_order.side_effect = requests.exceptions.ConnectionError("reset")
    res = await ex.open_position("SOLUSDT", "long", 50, 2, 3.0, None, client_id="k2")
    assert not res["success"] and res["uncertain"] and "исход неизвестен" in res["error"]
    assert c.place_order.call_count == 1
    assert c.get_order_history.call_count == bx.LOOKUP_TRIES


@pytest.mark.asyncio
async def test_bybit_timeout_order_rejected_is_definitive():
    ex, c = _bybit()
    c.place_order.side_effect = requests.exceptions.ReadTimeout("t")
    c.get_order_history.return_value = {"retCode": 0, "result": {"list": [
        {"orderId": "o8", "orderStatus": "Rejected", "cumExecQty": "0", "avgPrice": ""}]}}
    res = await ex.add_to_position("SOLUSDT", "long", 50, client_id="k3")
    assert not res["success"] and not res["uncertain"]


@pytest.mark.asyncio
async def test_bybit_without_key_and_exchange_refusal_raise_as_before():
    ex, c = _bybit()
    c.place_order.side_effect = requests.exceptions.ReadTimeout("t")
    with pytest.raises(requests.exceptions.ReadTimeout):
        await ex.add_to_position("SOLUSDT", "long", 50)
    c.place_order.side_effect = InvalidRequestError(request="r", message="insufficient balance", status_code=110007,
                                                    time="0", resp_headers={})
    with pytest.raises(InvalidRequestError):
        await ex.add_to_position("SOLUSDT", "long", 50, client_id="k4")
    c.get_order_history.assert_not_called()


@pytest.mark.asyncio
async def test_bybit_find_order_open_then_history_and_blind():
    ex, c = _bybit()
    assert await ex.find_order("SOLUSDT", "k") is None
    c.get_open_orders.return_value = {"retCode": 0, "result": {"list": [
        {"orderId": "o9", "orderStatus": "New", "cumExecQty": "0"}]}}
    found = await ex.find_order("SOLUSDT", "k")
    assert found["order_id"] == "o9" and not found["filled"] and not found["final"]
    c.get_open_orders.return_value = {"retCode": 10002, "retMsg": "timestamp"}
    with pytest.raises(RuntimeError):
        await ex.find_order("SOLUSDT", "k")


# ---------- Bitget ----------

def _bitget(**over):
    return BitgetExecutorAdapter("k", "s", "p", client=_client(**over))


@pytest.mark.asyncio
async def test_bitget_sends_client_oid():
    a = _bitget()
    await a.add_to_position("SOLUSDT", "long", 30, client_id="kb1p1n2xff")
    assert a._ex.create_order.call_args.args[5]["clientOid"] == "kb1p1n2xff"


@pytest.mark.asyncio
async def test_bitget_timeout_but_filled_is_success_without_resend():
    detail = AsyncMock(return_value={"data": {"orderId": "b9", "state": "filled", "baseVolume": "0.3",
                                              "priceAvg": "101"}})
    a = _bitget(create_order=AsyncMock(side_effect=ccxt.RequestTimeout("timeout")),
                private_mix_get_v2_mix_order_detail=detail)
    res = await a.add_to_position("SOLUSDT", "long", 30, client_id="k5")
    assert res["success"] and res["orderId"] == "b9" and res["fill_price"] == 101
    assert a._ex.create_order.await_count == 1
    assert detail.call_args.args[0]["clientOid"] == "k5"


@pytest.mark.asyncio
async def test_bitget_timeout_not_found_is_uncertain():
    a = _bitget(create_order=AsyncMock(side_effect=ccxt.NetworkError("reset")),
                private_mix_get_v2_mix_order_detail=AsyncMock(side_effect=ccxt.OrderNotFound("40109")))
    res = await a.open_position("SOLUSDT", "long", 50, 3, 10, 20, client_id="k6")
    assert not res["success"] and res["uncertain"]
    assert a._ex.create_order.await_count == 1


@pytest.mark.asyncio
async def test_bitget_exchange_refusal_is_definitive():
    a = _bitget(create_order=AsyncMock(side_effect=ccxt.InsufficientFunds("no margin")))
    res = await a.add_to_position("SOLUSDT", "long", 30, client_id="k7")
    assert not res["success"] and not res.get("uncertain")


# ---------- добор: движок + сценарий ----------

def _keyed(executor):
    executor.supports_client_id = True
    executor.find_order = AsyncMock(return_value=None)
    executor.get_open_position_size = AsyncMock(return_value=1.0)
    return executor


@pytest.mark.asyncio
async def test_add_uncertain_keeps_key_pauses_and_rechecks_instead_of_resending():
    engine, bot, pos, db, ex = _make_engine_after_entry()
    _keyed(ex)
    ex.add_to_position = AsyncMock(return_value={"success": False, "uncertain": True, "error": "нет ответа"})
    await engine._add_pyramiding_order(ENTRY_PRICE * 1.05)
    key = engine._add_key
    assert key and ex.add_to_position.call_args.kwargs["client_id"] == key
    assert engine._add_retry_at > time.time() + ADD_RETRY_SEC - 5

    # повтор: ордер нашёлся исполненным — записываем его, новый не шлём
    ex.find_order = AsyncMock(return_value={"order_id": "o7", "filled": True, "qty": 0.5,
                                            "avg_price": 52600.0, "status": "Filled", "final": True})
    await engine._add_pyramiding_order(ENTRY_PRICE * 1.06)
    ex.find_order.assert_awaited_once_with(bot.symbol, key)
    assert ex.add_to_position.await_count == 1
    assert len(engine.calculator.orders) == 2 and engine.calculator.orders[-1].price == 52600.0
    assert engine._add_key is None


@pytest.mark.asyncio
async def test_add_recheck_not_found_resends_with_same_key():
    engine, bot, pos, db, ex = _make_engine_after_entry()
    _keyed(ex)
    engine._add_key = "kb1p1n2xaaa"
    await engine._add_pyramiding_order(ENTRY_PRICE * 1.05)
    ex.find_order.assert_awaited_once()
    assert ex.add_to_position.call_args.kwargs["client_id"] == "kb1p1n2xaaa"
    assert engine._add_key is None and len(engine.calculator.orders) == 2


@pytest.mark.asyncio
async def test_add_exception_pauses_and_keeps_key():
    engine, bot, pos, db, ex = _make_engine_after_entry()
    _keyed(ex)
    ex.add_to_position = AsyncMock(side_effect=RuntimeError("socket closed"))
    await engine._add_pyramiding_order(ENTRY_PRICE * 1.05)
    assert engine._add_key is not None and engine._add_retry_at > time.time() + ADD_RETRY_SEC - 5
    db.rollback.assert_awaited()


@pytest.mark.asyncio
async def test_add_definitive_failure_drops_key():
    engine, bot, pos, db, ex = _make_engine_after_entry()
    _keyed(ex)
    ex.add_to_position = AsyncMock(return_value={"success": False, "error": "insufficient margin"})
    await engine._add_pyramiding_order(ENTRY_PRICE * 1.05)
    assert engine._add_key is None and engine._add_retry_at > time.time()


# ---------- вход ----------

def _idle_engine():
    bot = make_mock_bot(config=dict(BASE_CONFIG), state="IDLE")
    bot.runtime_state = None
    db = AsyncMock()
    db.add, db.flush, db.commit, db.rollback = MagicMock(), AsyncMock(), AsyncMock(), AsyncMock()
    engine, ex, market, pub = _make_engine(bot, None, db)
    return engine, bot, db, _keyed(ex)


@pytest.mark.asyncio
async def test_entry_uncertain_saves_key_then_next_entry_adopts_filled_order():
    engine, bot, db, ex = _idle_engine()
    ex.open_position = AsyncMock(return_value={"success": False, "uncertain": True, "error": "нет ответа"})
    res = await engine.manual_entry()
    assert not res["success"] and res["uncertain"]
    key = ex.open_position.call_args.kwargs["client_id"]
    assert order_keys.pending_entry(bot) == key
    db.commit.assert_awaited()  # ключ переживёт движок (вход по сигналу — новый движок)

    ex.find_order = AsyncMock(return_value={"order_id": "o7", "filled": True, "qty": 0.01,
                                            "avg_price": 50100.0, "status": "Filled", "final": True})
    res = await engine.manual_entry()
    assert res["success"] and res["price"] == 50100.0
    assert ex.open_position.await_count == 1  # второго входа нет
    ex.update_stop_and_tp.assert_awaited_once()  # стоп на бирже ставится и для найденного входа
    assert order_keys.pending_entry(bot) is None and engine.current_state == BotState.PYRAMIDING


@pytest.mark.asyncio
async def test_entry_filled_but_position_gone_enters_with_new_key():
    engine, bot, db, ex = _idle_engine()
    bot.runtime_state = {"entry_key": "kb1eold"}
    ex.find_order = AsyncMock(return_value={"order_id": "o7", "filled": True, "qty": 0.01,
                                            "avg_price": 50100.0, "status": "Filled", "final": True})
    ex.get_open_position_size = AsyncMock(return_value=0.0)  # позицию уже закрыли (стоп, вручную)
    res = await engine.manual_entry()
    assert res["success"]
    new_key = ex.open_position.call_args.kwargs["client_id"]
    assert new_key != "kb1eold" and order_keys.pending_entry(bot) is None


@pytest.mark.asyncio
async def test_entry_recheck_blind_does_not_send():
    engine, bot, db, ex = _idle_engine()
    bot.runtime_state = {"entry_key": "kb1eold"}
    ex.find_order = AsyncMock(side_effect=RuntimeError("timeout"))
    res = await engine.manual_entry()
    assert not res["success"] and res["uncertain"]
    ex.open_position.assert_not_awaited()
    assert order_keys.pending_entry(bot) == "kb1eold"


@pytest.mark.asyncio
async def test_entry_recheck_not_found_resends_same_key():
    engine, bot, db, ex = _idle_engine()
    bot.runtime_state = {"entry_key": "kb1eold"}
    res = await engine.manual_entry()
    assert res["success"] and ex.open_position.call_args.kwargs["client_id"] == "kb1eold"
    assert order_keys.pending_entry(bot) is None


@pytest.mark.asyncio
async def test_unkeyed_executor_unchanged():
    """paper и Cryptorg: без ключей, вызов как раньше."""
    bot = make_mock_bot(config=dict(BASE_CONFIG), state="IDLE")
    db = AsyncMock()
    db.add, db.flush, db.commit, db.rollback = MagicMock(), AsyncMock(), AsyncMock(), AsyncMock()
    engine, ex, _, _ = _make_engine(bot, None, db)
    assert (await engine.manual_entry())["success"]
    assert "client_id" not in ex.open_position.call_args.kwargs


@pytest.mark.asyncio
async def test_limit_entry_failure_pauses_retries():
    engine, bot, db, ex = _idle_engine()
    bot.state = engine.current_state = BotState.WAITING
    bot.limit_entry_price = ENTRY_PRICE * 1.01
    ex.open_position = AsyncMock(return_value={"success": False, "uncertain": True, "error": "нет ответа"})
    engine.session = MagicMock()
    await engine._execute_entry()
    assert engine._entry_retry_at > time.time() + ENTRY_RETRY_SEC - 5
    await engine.on_price_update(ENTRY_PRICE)  # цена за лимитом, но пауза — второй попытки нет
    assert ex.open_position.await_count == 1
