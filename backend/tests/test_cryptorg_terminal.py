"""Терминал на Cryptorg: вебхук только по рынку, SL/TP в % от цены, чтение — ключом Bybit."""
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.adapters.cryptorg_terminal import CryptorgTerminalAdapter, pct_from
from app.domain.terminal.orders import OrderRequest


def _adapter(positions=None, reader=True):
    ex = MagicMock()
    ex.open_position = AsyncMock(return_value={"success": True, "avg_price": 100.0, "exchange_size": 1.0})
    ex.add_to_position = AsyncMock(return_value={"success": True, "avg_price": 99.0, "exchange_size": 2.0})
    ex.close_position = AsyncMock(return_value={"success": True})
    ex.update_stop_and_tp = AsyncMock(return_value={"success": True})
    r = None
    if reader:
        r = MagicMock()
        r.last_price = AsyncMock(return_value=100.0)
        r.open_positions = AsyncMock(return_value={"ok": True, "positions": positions or []})
    return CryptorgTerminalAdapter(ex, r), ex


def req(**kw):
    base = dict(symbol="SOLUSDT", side="LONG", order_type="market", amount_usdt=100, leverage=3)
    base.update(kw)
    return OrderRequest(**base)


def test_pct_from():
    assert pct_from(100, 95) == 5.0
    assert pct_from(100, 110) == 10.0
    assert pct_from(100, None) is None


@pytest.mark.asyncio
async def test_open_converts_prices_to_percent():
    a, ex = _adapter()
    res = await a.place(req(stop_loss=98, take_profit=106))
    assert res["success"], res
    ex.open_position.assert_awaited_once_with("SOLUSDT", "long", 100, 3, 2.0, 6.0)


@pytest.mark.asyncio
async def test_existing_position_means_average_not_open():
    a, ex = _adapter(positions=[{"symbol": "SOLUSDT", "side": "LONG", "avg_price": 100.0,
                                 "stop_loss": 95.0, "take_profit": None}])
    res = await a.place(req(take_profit=110))
    assert res["success"]
    ex.open_position.assert_not_called()
    ex.add_to_position.assert_awaited_once_with("SOLUSDT", "long", 100)
    # стоп с биржи сохраняется, тейк новый; % — от новой средней 99
    sl, tp = ex.update_stop_and_tp.call_args.args[2:]
    assert sl == pytest.approx(4.0404, abs=1e-3) and tp == pytest.approx(11.1111, abs=1e-3)


@pytest.mark.asyncio
async def test_limit_and_partial_refused():
    a, ex = _adapter()
    assert not (await a.place(req(order_type="limit", price=95)))["success"]
    assert not (await a.close("SOLUSDT", "LONG", 0.5))["success"]
    assert not (await a.close("SOLUSDT", "LONG", 1.0, price=105))["success"]
    assert not (await a.cancel("SOLUSDT", "1"))["success"]
    ex.open_position.assert_not_called()
    ex.close_position.assert_not_called()


@pytest.mark.asyncio
async def test_without_reader_nothing_is_sent():
    a, ex = _adapter(reader=False)
    assert not (await a.place(req()))["success"]
    assert not (await a.wallet_balance())["ok"]
    ex.open_position.assert_not_called()


@pytest.mark.asyncio
async def test_stops_keep_other_level_and_remove_with_zero():
    a, ex = _adapter(positions=[{"symbol": "SOLUSDT", "side": "SHORT", "avg_price": 100.0,
                                 "stop_loss": 104.0, "take_profit": 90.0}])
    await a.set_stops("SOLUSDT", "SHORT", 103.0, None)
    assert ex.update_stop_and_tp.call_args.args == ("SOLUSDT", "short", 3.0, 10.0)
    await a.set_stops("SOLUSDT", "SHORT", None, 0)
    assert ex.update_stop_and_tp.call_args.args == ("SOLUSDT", "short", 4.0, None)
