"""Портфель: баланс и позиции счёта Bybit, позиции бумажных ботов по mark-цене."""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.adapters.bybit_executor import BybitExecutorAdapter
from app.api.routes.portfolio import paper_rows


def _ex(client):
    ex = BybitExecutorAdapter.__new__(BybitExecutorAdapter)
    ex._testnet, ex._hedge, ex._client = False, False, client
    return ex


POS = {"symbol": "SOLUSDT", "side": "Sell", "size": "2", "avgPrice": "150", "markPrice": "140",
       "positionValue": "280", "unrealisedPnl": "20", "leverage": "3", "liqPrice": "", "stopLoss": "160",
       "takeProfit": "0", "createdTime": "1700000000000"}


@pytest.mark.asyncio
async def test_open_positions_skips_empty_rows():
    c = MagicMock()
    c.get_positions.return_value = {"retCode": 0, "result": {"list": [POS, {**POS, "symbol": "ETHUSDT", "size": "0"}]}}
    res = await _ex(c).open_positions()
    assert res["ok"] and len(res["positions"]) == 1
    p = res["positions"][0]
    assert (p["symbol"], p["side"], p["size"], p["unrealized_pnl"], p["stop_loss"], p["take_profit"], p["liq_price"]) == \
        ("SOLUSDT", "SHORT", 2.0, 20.0, 160.0, None, None)


@pytest.mark.asyncio
async def test_open_positions_api_error():
    c = MagicMock()
    c.get_positions.return_value = {"retCode": 10003, "retMsg": "API key is invalid."}
    assert await _ex(c).open_positions() == {"ok": False, "error": "API key is invalid."}


@pytest.mark.asyncio
async def test_wallet_balance_unified():
    c = MagicMock()
    c.get_wallet_balance.return_value = {"retCode": 0, "result": {"list": [{
        "totalEquity": "1050.5", "totalWalletBalance": "1000", "totalAvailableBalance": "800",
        "totalPerpUPL": "50.5", "totalInitialMargin": "200"}]}}
    b = await _ex(c).wallet_balance()
    assert b == {"ok": True, "account_type": "UNIFIED", "equity": 1050.5, "wallet": 1000.0,
                 "available": 800.0, "unrealized_pnl": 50.5, "margin": 200.0}


@pytest.mark.asyncio
async def test_wallet_balance_falls_back_to_classic_contract():
    c = MagicMock()
    c.get_wallet_balance.side_effect = [
        {"retCode": 10001, "retMsg": "accountType only support UNIFIED"},
        {"retCode": 0, "result": {"list": [{"coin": [
            {"coin": "BTC", "equity": "1"},
            {"coin": "USDT", "equity": "510", "walletBalance": "500", "availableToWithdraw": "400",
             "unrealisedPnl": "10", "totalPositionIM": "100"}]}]}},
    ]
    b = await _ex(c).wallet_balance()
    assert b["account_type"] == "CONTRACT" and b["equity"] == 510.0 and b["available"] == 400.0
    assert c.get_wallet_balance.call_args_list[1].kwargs == {"accountType": "CONTRACT", "coin": "USDT"}


def _hit(symbol, side, size, avg, sl=None):
    pos = SimpleNamespace(total_size=size, average_price=avg, trailing_sl=None, current_sl=sl)
    return {"bot_id": 1, "name": "b", "position": pos, "bot": SimpleNamespace(forward_test="donchian/long")}


def test_paper_rows_pnl_by_mark_and_side():
    bots = {(None, "ETHUSDT", "LONG"): _hit("ETHUSDT", "LONG", 2, 100, sl=90),
            (None, "SOLUSDT", "SHORT"): _hit("SOLUSDT", "SHORT", 10, 50),
            (None, "XRPUSDT", "LONG"): _hit("XRPUSDT", "LONG", 0, 1)}  # закрытая по размеру — пропускается
    rows = paper_rows(bots, {"ETHUSDT": 110.0})
    eth, sol = rows
    assert eth["unrealized_pnl"] == 20.0 and eth["stop_loss"] == 90 and eth["forward_test"] == "donchian/long"
    assert sol["mark_price"] is None and sol["unrealized_pnl"] is None and sol["value_usdt"] == 500.0
    assert len(rows) == 2
