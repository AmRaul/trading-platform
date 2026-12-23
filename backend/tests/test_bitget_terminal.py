"""Bitget-адаптер терминала: ccxt-клиент подменён, проверяем запросы к бирже и разбор ответов."""
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.adapters.bitget_terminal import BitgetTerminalAdapter
from app.domain.terminal.orders import OrderRequest

MKT = {"id": "SOLUSDT", "symbol": "SOL/USDT:USDT", "swap": True, "linear": True, "settle": "USDT",
       "limits": {"amount": {"min": 0.1}}}
SPOT = {"id": "SOLUSDT", "symbol": "SOL/USDT", "swap": False, "linear": None, "settle": None}


def _client(**over):
    c = MagicMock()
    c.markets = {"SOL/USDT": SPOT, "SOL/USDT:USDT": MKT}
    c.load_markets = AsyncMock()
    c.fetch_ticker = AsyncMock(return_value={"last": 100.0, "info": {"markPrice": "100.1"}})
    c.amount_to_precision = MagicMock(side_effect=lambda s, a: f"{int(a * 10) / 10}")
    c.price_to_precision = MagicMock(side_effect=lambda s, p: str(p))
    c.set_position_mode = AsyncMock()
    c.set_leverage = AsyncMock()
    c.create_order = AsyncMock(return_value={"id": "b1"})
    c.private_mix_get_v2_mix_order_orders_plan_pending = AsyncMock(return_value={"data": {"entrustedList": [
        {"symbol": "SOLUSDT", "planType": "pos_loss", "posSide": "long", "triggerPrice": "90", "orderId": "p1"},
        {"symbol": "SOLUSDT", "planType": "pos_profit", "posSide": "long", "triggerPrice": "120", "orderId": "p2"},
    ]}})
    c.private_mix_get_v2_mix_position_all_position = AsyncMock(return_value={"data": [
        {"symbol": "SOLUSDT", "holdSide": "long", "total": "2", "openPriceAvg": "95", "markPrice": "100",
         "unrealizedPL": "10", "leverage": "3", "liquidationPrice": "40", "cTime": "1700000000000"},
        {"symbol": "BTCUSDT", "holdSide": "short", "total": "0"},
    ]})
    c.private_mix_post_v2_mix_order_place_pos_tpsl = AsyncMock(return_value={"code": "00000"})
    c.private_mix_post_v2_mix_order_cancel_plan_order = AsyncMock(return_value={"code": "00000"})
    for k, v in over.items():
        setattr(c, k, v)
    return c


def _req(**kw):
    base = dict(symbol="SOLUSDT", side="LONG", order_type="market", amount_usdt=50, leverage=3)
    base.update(kw)
    return OrderRequest(**base)


@pytest.mark.asyncio
async def test_market_is_perp_not_spot():
    a = BitgetTerminalAdapter("k", "s", "p", client=_client())
    assert (await a._market("SOLUSDT"))["symbol"] == "SOL/USDT:USDT"
    assert await a.mark_price("SOLUSDT") == 100.1


@pytest.mark.asyncio
async def test_place_market_with_stops_in_hedge():
    c = _client()
    a = BitgetTerminalAdapter("k", "s", "p", client=c)
    res = await a.place(_req(stop_loss=90, take_profit=120, client_id="cid"))
    assert res == {"success": True, "order_id": "b1", "qty": 0.5, "price": 100.0}
    sym, typ, side, amt, price, params = c.create_order.call_args.args
    assert (sym, typ, side, amt, price) == ("SOL/USDT:USDT", "market", "buy", 0.5, None)
    assert params["hedged"] is True and params["stopLoss"] == {"triggerPrice": 90}
    assert params["takeProfit"] == {"triggerPrice": 120} and params["clientOrderId"] == "cid"
    c.set_leverage.assert_awaited_once()


@pytest.mark.asyncio
async def test_place_below_min_lot_refused():
    c = _client()
    res = await BitgetTerminalAdapter("k", "s", "p", client=c).place(_req(amount_usdt=5))
    assert not res["success"] and "минимального лота" in res["error"]
    c.create_order.assert_not_awaited()


@pytest.mark.asyncio
async def test_hedge_switch_fails_falls_back_to_account_mode():
    c = _client(set_position_mode=AsyncMock(side_effect=Exception("has positions")),
                private_mix_get_v2_mix_account_account=AsyncMock(return_value={"data": {"posMode": "one_way_mode"}}))
    a = BitgetTerminalAdapter("k", "s", "p", client=c)
    await a.place(_req())
    assert c.create_order.call_args.args[5]["hedged"] is False


@pytest.mark.asyncio
async def test_exchange_error_is_returned_not_raised():
    c = _client(create_order=AsyncMock(side_effect=Exception("Insufficient balance")))
    res = await BitgetTerminalAdapter("k", "s", "p", client=c).place(_req())
    assert not res["success"] and "Insufficient balance" in res["error"]


@pytest.mark.asyncio
async def test_positions_carry_stops_from_plan_orders():
    res = await BitgetTerminalAdapter("k", "s", "p", client=_client()).open_positions()
    assert res["ok"] and len(res["positions"]) == 1
    p = res["positions"][0]
    assert (p["side"], p["size"], p["stop_loss"], p["take_profit"], p["value_usdt"]) == ("LONG", 2.0, 90.0, 120.0, 200.0)


@pytest.mark.asyncio
async def test_set_stops_remove_sl_and_move_tp():
    c = _client()
    res = await BitgetTerminalAdapter("k", "s", "p", client=c).set_stops("SOLUSDT", "LONG", 0, 125)
    assert res["success"]
    cancel = c.private_mix_post_v2_mix_order_cancel_plan_order.call_args.args[0]
    assert cancel["orderIdList"] == [{"orderId": "p1"}] and cancel["planType"] == "pos_loss"
    req = c.private_mix_post_v2_mix_order_place_pos_tpsl.call_args.args[0]
    assert req["holdSide"] == "long" and req["stopSurplusTriggerPrice"] == "125"
    assert "stopLossTriggerPrice" not in req


@pytest.mark.asyncio
async def test_close_half_with_limit_is_reduce_only():
    c = _client()
    res = await BitgetTerminalAdapter("k", "s", "p", client=c).close("SOLUSDT", "LONG", 0.5, 105)
    assert res["success"] and res["qty"] == 1.0
    sym, typ, side, amt, price, params = c.create_order.call_args.args
    assert (typ, side, amt, price) == ("limit", "sell", 1.0, 105) and params["reduceOnly"] is True


@pytest.mark.asyncio
async def test_close_refuses_far_price_and_missing_position():
    a = BitgetTerminalAdapter("k", "s", "p", client=_client())
    assert "50%" in (await a.close("SOLUSDT", "LONG", 1, 300))["error"]
    assert "нет открытой позиции" in (await a.close("SOLUSDT", "SHORT"))["error"]


@pytest.mark.asyncio
async def test_history_maps_closed_positions():
    c = _client(private_mix_get_v2_mix_position_history_position=AsyncMock(return_value={"data": {"list": [
        {"symbol": "SOLUSDT", "holdSide": "short", "closeTotalPos": "3", "openAvgPrice": "100",
         "closeAvgPrice": "90", "netProfit": "29.5", "utime": "1700000000000"}], "endId": None}}))
    res = await BitgetTerminalAdapter("k", "s", "p", client=c).account_overview(days=7, now_ms=1700000500000)
    assert res["ok"] and res["closed"][0]["side"] == "SHORT" and res["closed"][0]["pnl"] == 29.5


@pytest.mark.asyncio
async def test_klines_overlap_pages_and_skip_prelisting():
    from app.adapters.bitget_terminal import bitget_klines
    iv = 60_000
    listed = 10 * 200 * iv  # монета появилась на 2000-й минуте

    async def fetch(sym, tf, since, limit):
        # как Bitget: окно [since, since+limit*iv), свеча ровно на since не отдаётся
        return [[t, 1, 2, 0.5, 1.5, 10] for t in range(since + iv, since + limit * iv, iv) if t >= listed]

    c = _client(fetch_ohlcv=AsyncMock(side_effect=fetch))
    c.parse_timeframe = MagicMock(return_value=60)
    end = listed + 999 * iv
    rows = await bitget_klines("SOLUSDT", "1", 0, end, client=c)
    ts = [r["timestamp"] for r in rows]
    assert ts[0] == listed and ts[-1] == end and len(ts) == 1000
    assert all(b - a == iv for a, b in zip(ts, ts[1:]))
    assert await bitget_klines("NOPEUSDT", "1", 0, end, client=c) == []


@pytest.mark.asyncio
async def test_wallet_balance_zero_is_a_balance():
    """Пустой фьючерсный счёт (деньги на споте) — баланс 0, а не «баланс не получен»."""
    from types import SimpleNamespace
    from app.adapters.bitget_terminal import BitgetTerminalAdapter

    async def accounts(params):
        return {"data": [{"marginCoin": "USDT", "accountEquity": "0", "usdtEquity": "0", "available": "0",
                          "crossedMaxAvailable": "0", "unrealizedPL": "0", "locked": "0"}]}
    ad = BitgetTerminalAdapter("k", "s", "p", client=SimpleNamespace(private_mix_get_v2_mix_account_accounts=accounts))
    bal = await ad.wallet_balance()
    assert bal["ok"] and bal["equity"] == 0.0 and bal["available"] == 0.0


@pytest.mark.asyncio
async def test_fills_map_side_and_action():
    c = _client(private_mix_get_v2_mix_order_fill_history=AsyncMock(return_value={"data": {"fillList": [
        {"cTime": "1700000200000", "price": "90", "baseVolume": "3", "side": "buy", "tradeSide": "close"},
        {"cTime": "1700000100000", "price": "100", "baseVolume": "3", "side": "sell", "tradeSide": "open"},
        {"cTime": "1700000150000", "price": "95", "baseVolume": "1", "side": "buy", "tradeSide": "buy_single"},
    ], "endId": None}}))
    res = await BitgetTerminalAdapter("k", "s", "p", client=c).fills("SOLUSDT", days=7, now_ms=1700000500000)
    assert res["ok"]
    assert [(f["side"], f["action"], f["price"]) for f in res["fills"]] == [
        ("sell", "open", 100.0), ("buy", None, 95.0), ("buy", "close", 90.0)]
    assert c.private_mix_get_v2_mix_order_fill_history.call_args.args[0]["symbol"] == "SOLUSDT"
