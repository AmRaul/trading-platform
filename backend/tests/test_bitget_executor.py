"""Bitget-исполнитель ботов: порт ExchangeExecutor поверх ccxt (клиент подменён)."""
from unittest.mock import AsyncMock, MagicMock

import pytest

import app.adapters.bitget_executor as be
from app.adapters.bitget_executor import BitgetExecutorAdapter
from app.ports.exchange_executor import ExchangeExecutor
from tests.test_bitget_terminal import _client

be.AVG_PRICE_PAUSE_SEC = 0


def _ex(**over):
    return BitgetExecutorAdapter("k", "s", "p", client=_client(**over))


def test_implements_port():
    assert isinstance(_ex(), ExchangeExecutor)


@pytest.mark.asyncio
async def test_open_sets_sl_tp_from_avg_price():
    a = _ex()
    res = await a.open_position("SOLUSDT", "long", 50, 3, sl_percent=10, tp_percent=20)
    assert res["success"] and res["orderId"] == "b1"
    sym, typ, side, amt, price, params = a._ex.create_order.call_args.args
    assert (typ, side, amt, params["hedged"]) == ("market", "buy", 0.5, True)
    a._ex.set_leverage.assert_awaited_once()
    req = a._ex.private_mix_post_v2_mix_order_place_pos_tpsl.call_args.args[0]
    # средняя позиции 95: SL −10% = 85.5, TP +20% = 114
    assert req["holdSide"] == "long" and float(req["stopLossTriggerPrice"]) == pytest.approx(85.5)
    assert float(req["stopSurplusTriggerPrice"]) == pytest.approx(114)


@pytest.mark.asyncio
async def test_open_short_stops_mirror():
    pos = AsyncMock(return_value={"data": [{"symbol": "SOLUSDT", "holdSide": "short", "total": "1",
                                            "openPriceAvg": "100", "markPrice": "100"}]})
    a = _ex(private_mix_get_v2_mix_position_all_position=pos)
    await a.open_position("SOLUSDT", "short", 50, 2, sl_percent=5, tp_percent=6)
    assert a._ex.create_order.call_args.args[2] == "sell"
    req = a._ex.private_mix_post_v2_mix_order_place_pos_tpsl.call_args.args[0]
    assert float(req["stopLossTriggerPrice"]) == pytest.approx(105)
    assert float(req["stopSurplusTriggerPrice"]) == pytest.approx(94)


@pytest.mark.asyncio
async def test_open_refused_in_one_way_mode():
    a = _ex(set_position_mode=AsyncMock(side_effect=Exception("has positions")),
            private_mix_get_v2_mix_account_account=AsyncMock(return_value={"data": {"posMode": "one_way_mode"}}))
    res = await a.open_position("SOLUSDT", "long", 50, 3, 10, 20)
    assert not res["success"] and "режиме хеджа" in res["error"]
    a._ex.create_order.assert_not_awaited()
    assert a._hedged is None  # режим перепроверится при следующей попытке


@pytest.mark.asyncio
async def test_add_does_not_touch_leverage():
    a = _ex()
    res = await a.add_to_position("SOLUSDT", "long", 30)
    assert res["success"] and res["quantity"] == 30
    a._ex.set_leverage.assert_not_awaited()


@pytest.mark.asyncio
async def test_close_whole_position_from_exchange():
    a = _ex()
    res = await a.close_position("SOLUSDT", "LONG")
    assert res == {"success": True, "symbol": "SOLUSDT"}
    sym, typ, side, amt, price, params = a._ex.create_order.call_args.args
    assert (typ, side, amt, params["reduceOnly"]) == ("market", "sell", 2.0, True)


@pytest.mark.asyncio
async def test_close_already_closed_and_blind():
    a = _ex()
    assert (await a.close_position("SOLUSDT", "SHORT"))["already_closed"] is True
    blind = _ex(private_mix_get_v2_mix_position_all_position=AsyncMock(side_effect=Exception("timeout")))
    res = await blind.close_position("SOLUSDT", "LONG")
    assert not res["success"]
    blind._ex.create_order.assert_not_awaited()


@pytest.mark.asyncio
async def test_position_size_for_reconcile():
    a = _ex()
    assert await a.get_open_position_size("SOLUSDT", "long") == 2.0
    assert await a.get_open_position_size("SOLUSDT", "SHORT") == 0.0
    blind = _ex(private_mix_get_v2_mix_position_all_position=AsyncMock(side_effect=Exception("x")))
    assert await blind.get_open_position_size("SOLUSDT", "LONG") is None


@pytest.mark.asyncio
async def test_update_stop_keeps_tp_when_none():
    a = _ex()
    res = await a.update_stop_and_tp("SOLUSDT", "long", sl_percent=2)
    assert res["success"]
    req = a._ex.private_mix_post_v2_mix_order_place_pos_tpsl.call_args.args[0]
    assert float(req["stopLossTriggerPrice"]) == pytest.approx(93.1) and "stopSurplusTriggerPrice" not in req


@pytest.mark.asyncio
async def test_factory_builds_bitget(monkeypatch):
    from types import SimpleNamespace
    from app.adapters import executor_factory as f
    acc = SimpleNamespace(id=5, api_key="k", api_secret="s", passphrase="p", exchange="bitget")
    db = MagicMock()
    db.execute = AsyncMock(return_value=MagicMock(scalar_one_or_none=MagicMock(return_value=acc)))
    monkeypatch.setattr(be, "decrypt", lambda v: v)
    bot = SimpleNamespace(id=1, exchange="bitget", exchange_account_id=5, config={})
    ex1 = await f.build_executor(bot, db)
    ex2 = await f.build_executor(bot, db)
    assert isinstance(ex1, BitgetExecutorAdapter) and ex1 is ex2  # один клиент на счёт
    await be.drop_bitget_adapter(5)
    with pytest.raises(ValueError):
        await f.build_executor(SimpleNamespace(id=2, exchange="bitget", exchange_account_id=None, config={}), db)
