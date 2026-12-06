"""Плечо бота выставляется на Bybit перед входом: без этого действует плечо монеты в аккаунте."""
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from app.adapters.bybit_executor import BybitExecutorAdapter


def _ex(set_leverage):
    ex = BybitExecutorAdapter.__new__(BybitExecutorAdapter)
    ex._testnet, ex._hedge = False, False
    c = MagicMock()
    c.get_tickers.return_value = {"retCode": 0, "result": {"list": [{"lastPrice": "100"}]}}
    c.set_leverage.side_effect = set_leverage
    c.switch_position_mode.return_value = {"retCode": 0}
    c.place_order.return_value = {"retCode": 0, "result": {"orderId": "o1"}}
    c.get_positions.return_value = {"retCode": 0, "result": {"list": [{"avgPrice": "100", "size": "1"}]}}
    c.set_trading_stop.return_value = {"retCode": 0}
    ex._client = c
    BybitExecutorAdapter._instruments["main:SOLUSDT"] = (Decimal("0.1"), Decimal("0.1"), Decimal("0.01"))
    return ex, c


@pytest.mark.asyncio
async def test_leverage_set_before_order():
    ex, c = _ex(lambda **kw: {"retCode": 0})
    res = await ex.open_position("SOLUSDT", "long", 100.0, 3, 2.0, None)
    assert res["success"] is True, res
    c.set_leverage.assert_called_once_with(category="linear", symbol="SOLUSDT", buyLeverage="3", sellLeverage="3")
    assert "leverage" not in c.place_order.call_args.kwargs


@pytest.mark.asyncio
async def test_leverage_already_set_is_fine():
    def already(**kw):
        raise Exception("leverage not modified (ErrCode: 110043)")
    ex, c = _ex(already)
    assert (await ex.open_position("SOLUSDT", "long", 100.0, 3, 2.0, None))["success"] is True
    c.place_order.assert_called_once()


@pytest.mark.asyncio
async def test_leverage_error_blocks_entry():
    def too_high(**kw):
        raise Exception("leverage invalid (ErrCode: 10001)")
    ex, c = _ex(too_high)
    res = await ex.open_position("SOLUSDT", "long", 100.0, 3, 2.0, None)
    assert res["success"] is False and "плечо 3x" in res["error"]
    c.place_order.assert_not_called()
