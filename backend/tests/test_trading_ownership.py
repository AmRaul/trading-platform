"""Торговые роуты работают только с ботами текущего пользователя."""
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

import app.api.routes.trading as trading

ROUTES = [
    (trading.manual_entry, trading.ManualEntryRequest(bot_id=5, account_balance=0)),
    (trading.limit_entry, trading.LimitEntryRequest(bot_id=5, limit_price=1.0)),
    (trading.signal_entry, trading.SignalEntryRequest(bot_id=5)),
    (trading.cancel_limit_entry, trading.CancelLimitRequest(bot_id=5)),
    (trading.manual_close, trading.ManualCloseRequest(bot_id=5)),
]


def _db(owned: bool):
    db = AsyncMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = 5 if owned else None
    db.execute = AsyncMock(return_value=result)
    return db


def _user():
    u = MagicMock()
    u.id = 1
    return u


@pytest.fixture
def send(monkeypatch):
    m = AsyncMock(return_value={"success": True})
    monkeypatch.setattr(trading.trader_commands, "send", m)
    return m


EXPECTED = {"manual_entry": ("entry", {"account_balance": 0}), "limit_entry": ("limit_entry", {"limit_price": 1.0}),
            "signal_entry": ("signal_entry", {}), "cancel_limit_entry": ("cancel_entry", {}),
            "manual_close": ("close", {})}


@pytest.mark.asyncio
@pytest.mark.parametrize("route,request_body", ROUTES)
async def test_foreign_bot_is_404_and_untouched(route, request_body, send):
    with pytest.raises(HTTPException) as e:
        await route(request_body, _db(owned=False), _user())
    assert e.value.status_code == 404
    send.assert_not_called()  # команда для чужого бота даже не уходит в trader


@pytest.mark.asyncio
@pytest.mark.parametrize("route,request_body", ROUTES)
async def test_own_bot_sends_command(route, request_body, send):
    result = await route(request_body, _db(owned=True), _user())
    assert result == {"success": True}
    cmd, args = EXPECTED[route.__name__]
    send.assert_awaited_once_with(cmd, 5, args)


@pytest.mark.asyncio
async def test_trader_timeout_is_504(send):
    send.return_value = {"success": False, "timeout": True, "error": "trader не ответил"}
    with pytest.raises(HTTPException) as e:
        await trading.manual_close(trading.ManualCloseRequest(bot_id=5), _db(owned=True), _user())
    assert e.value.status_code == 504
