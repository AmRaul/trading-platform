"""Режим позиции Bybit: перед входом монета переводится в хедж (positionIdx 1/2), не вышло —
бот работает в режиме монеты; positionIdx не совпал с режимом — режим перечитывается."""
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from app.adapters.bybit_executor import BybitExecutorAdapter

MISMATCH = "position idx not match position mode (ErrCode: 10001) (ErrTime: 12:42:29)."


def _rows(*idx_size):
    return {"retCode": 0, "result": {"list": [
        {"positionIdx": i, "side": ("Buy" if i in (0, 1) else "Sell") if float(sz) else "",
         "size": sz, "avgPrice": "100" if float(sz) else "0"} for i, sz in idx_size]}}


def _ex(switch, positions):
    ex = BybitExecutorAdapter.__new__(BybitExecutorAdapter)
    ex._testnet, ex._hedge = False, False
    c = MagicMock()
    c.get_tickers.return_value = {"retCode": 0, "result": {"list": [{"lastPrice": "100"}]}}
    c.set_leverage.return_value = {"retCode": 0}
    c.switch_position_mode.side_effect = switch
    c.get_positions.return_value = positions
    c.place_order.return_value = {"retCode": 0, "result": {"orderId": "o1"}}
    c.set_trading_stop.return_value = {"retCode": 0}
    ex._client = c
    BybitExecutorAdapter._instruments["main:ETHUSDT"] = (Decimal("0.01"), Decimal("0.01"), Decimal("0.01"))
    return ex, c


def _raise(msg):
    def f(**kw):
        raise Exception(msg)
    return f


@pytest.mark.asyncio
@pytest.mark.parametrize("side,idx", [("long", 1), ("short", 2)])
async def test_entry_switches_to_hedge(side, idx):
    ex, c = _ex(lambda **kw: {"retCode": 0}, _rows((1, "1"), (2, "1")))
    assert (await ex.open_position("ETHUSDT", side, 100.0, 3, 2.0, None))["success"] is True
    c.switch_position_mode.assert_called_once_with(category="linear", symbol="ETHUSDT", mode=3)
    assert c.place_order.call_args.kwargs["positionIdx"] == idx
    assert c.set_trading_stop.call_args.kwargs["positionIdx"] == idx


@pytest.mark.asyncio
async def test_hedge_already_set_is_fine():
    ex, c = _ex(_raise("Position mode is not modified (ErrCode: 110025)"), _rows((1, "0"), (2, "0")))
    assert (await ex.open_position("ETHUSDT", "short", 100.0, 3, 2.0, None))["success"] is True
    assert c.place_order.call_args.kwargs["positionIdx"] == 2


@pytest.mark.asyncio
async def test_switch_refused_enters_in_coin_mode():
    # на монете открыта позиция в одностороннем режиме — Bybit не даёт сменить режим
    ex, c = _ex(_raise("position is not empty (ErrCode: 110024)"), _rows((0, "1")))
    assert (await ex.open_position("ETHUSDT", "long", 100.0, 3, 2.0, None))["success"] is True
    assert c.place_order.call_args.kwargs["positionIdx"] == 0


@pytest.mark.asyncio
async def test_close_after_restart_reads_mode_from_exchange():
    ex, c = _ex(None, _rows((1, "0"), (2, "0.5")))
    assert (await ex.close_position("ETHUSDT", "short"))["success"] is True
    kw = c.place_order.call_args.kwargs
    assert kw["positionIdx"] == 2 and kw["reduceOnly"] is True and kw["side"] == "Buy" and kw["qty"] == "0.5"
    c.switch_position_mode.assert_not_called()


@pytest.mark.asyncio
async def test_idx_mismatch_rereads_mode_and_retries_once():
    ex, c = _ex(None, _rows((1, "1"), (2, "0")))
    ex._modes()["ETHUSDT"] = False   # запомнили односторонний, а монету перевели в хедж
    calls = []

    def place(**kw):
        calls.append(kw["positionIdx"])
        if kw["positionIdx"] == 0:
            raise Exception(MISMATCH)
        return {"retCode": 0, "result": {"orderId": "o2"}}
    c.place_order.side_effect = place
    assert (await ex.add_to_position("ETHUSDT", "long", 100.0))["success"] is True
    assert calls == [0, 1]


@pytest.mark.asyncio
async def test_idx_mismatch_without_mode_change_raises():
    ex, c = _ex(None, _rows((0, "0")))
    c.place_order.side_effect = _raise(MISMATCH)
    with pytest.raises(Exception, match="position idx not match"):
        await ex.add_to_position("ETHUSDT", "long", 100.0)
    assert c.place_order.call_count == 1
