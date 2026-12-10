"""Терминал на Bybit: что уходит в API биржи при ручных ордерах."""
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from app.adapters.bybit_executor import BybitExecutorAdapter
from app.adapters.bybit_terminal import BybitTerminalAdapter
from app.domain.terminal.orders import OrderRequest


def _ex(positions=None):
    ex = BybitTerminalAdapter.__new__(BybitTerminalAdapter)
    ex._testnet, ex._hedge = False, False
    c = MagicMock()
    c.get_tickers.return_value = {"retCode": 0, "result": {"list": [{"lastPrice": "100", "markPrice": "100.1"}]}}
    c.set_leverage.return_value = {"retCode": 0}
    c.switch_position_mode.return_value = {"retCode": 0}
    c.place_order.return_value = {"retCode": 0, "result": {"orderId": "o1"}}
    c.get_positions.return_value = {"retCode": 0, "result": {"list": positions or []}}
    c.set_trading_stop.return_value = {"retCode": 0}
    c.cancel_order.return_value = {"retCode": 0}
    c.amend_order.return_value = {"retCode": 0}
    ex._client = c
    BybitExecutorAdapter._instruments["main:SOLUSDT"] = (Decimal("0.1"), Decimal("0.1"), Decimal("0.01"))
    return ex, c


def req(**kw):
    base = dict(symbol="SOLUSDT", side="LONG", order_type="market", amount_usdt=105, leverage=3)
    base.update(kw)
    return OrderRequest(**base)


@pytest.mark.asyncio
async def test_market_order_with_stops_in_hedge_mode():
    ex, c = _ex()
    res = await ex.place(req(stop_loss=95.123, take_profit=110, client_id="abc"))
    assert res["success"] is True, res
    kw = c.place_order.call_args.kwargs
    assert kw["side"] == "Buy" and kw["orderType"] == "Market" and kw["qty"] == "1"  # 105/100 → вниз до 0.1
    assert kw["positionIdx"] == 1  # монета переведена в хедж
    assert kw["stopLoss"] == "95.12" and kw["takeProfit"] == "110" and kw["tpslMode"] == "Full"
    assert kw["orderLinkId"] == "abc"
    c.set_leverage.assert_called_once()


@pytest.mark.asyncio
async def test_limit_short_price_rounded_to_tick():
    ex, c = _ex()
    res = await ex.place(req(side="SHORT", order_type="limit", price=101.237))
    assert res["success"] is True, res
    kw = c.place_order.call_args.kwargs
    assert kw["side"] == "Sell" and kw["orderType"] == "Limit" and kw["price"] == "101.24"
    assert kw["timeInForce"] == "GTC" and kw["positionIdx"] == 2


@pytest.mark.asyncio
async def test_invalid_order_never_reaches_exchange():
    ex, c = _ex()
    res = await ex.place(req(stop_loss=101))
    assert res["success"] is False and "стоп" in res["error"]
    c.place_order.assert_not_called()
    c.set_leverage.assert_not_called()


@pytest.mark.asyncio
async def test_exchange_exception_returned_as_error():
    ex, c = _ex()
    c.place_order.side_effect = Exception("ab not enough for new order (ErrCode: 110007)")
    res = await ex.place(req())
    assert res["success"] is False and "110007" in res["error"]


@pytest.mark.asyncio
async def test_close_half_rounds_down_to_lot():
    ex, c = _ex(positions=[{"side": "Buy", "size": "1.5", "avgPrice": "100", "positionIdx": 1}])
    res = await ex.close("SOLUSDT", "LONG", 0.5)
    assert res["success"] is True, res
    kw = c.place_order.call_args.kwargs
    assert kw["qty"] == "0.7" and kw["reduceOnly"] is True and kw["side"] == "Sell"


@pytest.mark.asyncio
async def test_close_without_position():
    ex, c = _ex(positions=[])
    res = await ex.close("SOLUSDT", "LONG")
    assert res["success"] is False
    c.place_order.assert_not_called()


@pytest.mark.asyncio
async def test_stops_remove_with_zero():
    ex, c = _ex(positions=[{"side": "Buy", "size": "1", "positionIdx": 1}])
    res = await ex.set_stops("SOLUSDT", "LONG", 0, 120.004)
    assert res["success"] is True
    kw = c.set_trading_stop.call_args.kwargs
    assert kw["stopLoss"] == "0" and kw["takeProfit"] == "120" and kw["positionIdx"] == 1


@pytest.mark.asyncio
async def test_open_orders_rows():
    ex, c = _ex()
    c.get_open_orders.return_value = {"retCode": 0, "result": {"list": [
        {"orderId": "1", "orderLinkId": "", "symbol": "SOLUSDT", "side": "Buy", "positionIdx": 1,
         "orderType": "Limit", "price": "95", "qty": "1", "reduceOnly": False, "stopOrderType": "",
         "orderStatus": "New", "createdTime": "1700000000000"},
        {"orderId": "2", "symbol": "SOLUSDT", "side": "Sell", "positionIdx": 0, "orderType": "Market",
         "price": "0", "qty": "1", "reduceOnly": True, "stopOrderType": "StopLoss", "triggerPrice": "90"},
    ], "nextPageCursor": ""}}
    res = await ex.open_orders()
    assert res["ok"]
    a, b = res["orders"]
    assert a["position_side"] == "LONG" and a["type"] == "limit" and a["price"] == 95 and a["client_id"] is None
    assert b["position_side"] == "LONG" and b["kind"] == "StopLoss" and b["trigger_price"] == 90


@pytest.mark.asyncio
async def test_close_with_limit_is_reduce_only_limit():
    ex, c = _ex(positions=[{"side": "Sell", "size": "2", "avgPrice": "100", "positionIdx": 2}])
    res = await ex.close("SOLUSDT", "SHORT", 1.0, price=95.004)
    assert res["success"] is True, res
    kw = c.place_order.call_args.kwargs
    assert kw["side"] == "Buy" and kw["orderType"] == "Limit" and kw["price"] == "95"
    assert kw["reduceOnly"] is True and kw["qty"] == "2" and kw["timeInForce"] == "GTC"


@pytest.mark.asyncio
async def test_close_limit_far_from_market_refused():
    ex, c = _ex(positions=[{"side": "Buy", "size": "1", "avgPrice": "100", "positionIdx": 1}])
    res = await ex.close("SOLUSDT", "LONG", 1.0, price=10)
    assert res["success"] is False
    c.place_order.assert_not_called()
