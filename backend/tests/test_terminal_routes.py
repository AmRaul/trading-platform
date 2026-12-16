"""Роуты терминала: позиции ботов не трогаются, ошибки биржи — 400, каждое действие в журнале."""
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

import app.api.routes.terminal as t


def _user():
    u = MagicMock()
    u.id = 1
    return u


@pytest.fixture
def ex(monkeypatch):
    acc = MagicMock(id=7)
    monkeypatch.setattr(t, "_account", AsyncMock(return_value=acc))
    adapter = MagicMock()
    adapter.place = AsyncMock(return_value={"success": True, "order_id": "o1"})
    adapter.close = AsyncMock(return_value={"success": True})
    adapter.set_stops = AsyncMock(return_value={"success": True})
    adapter.mark_price = AsyncMock(return_value=100.0)
    monkeypatch.setattr(t, "terminal_for", lambda exchange, a: adapter)
    return adapter


def _bot():
    b = MagicMock()
    b.id, b.name = 27, "Шорт SOL"
    return b


@pytest.mark.asyncio
async def test_order_on_bot_position_refused(monkeypatch, ex):
    monkeypatch.setattr(t, "bot_guard", AsyncMock(return_value=_bot()))
    body = t.OrderIn(symbol="solusdt", side="short", amount_usdt=100)
    with pytest.raises(HTTPException) as e:
        await t.place_order("bybit", 7, body, db=AsyncMock(), current_user=_user())
    assert e.value.status_code == 409 and "#27" in e.value.detail
    ex.place.assert_not_called()


@pytest.mark.asyncio
async def test_close_and_stops_on_bot_position_refused(monkeypatch, ex):
    monkeypatch.setattr(t, "bot_guard", AsyncMock(return_value=_bot()))
    with pytest.raises(HTTPException):
        await t.close_position("bybit", 7, t.CloseIn(symbol="SOLUSDT", side="SHORT"), db=AsyncMock(), current_user=_user())
    with pytest.raises(HTTPException):
        await t.set_stops("bybit", 7, t.StopsIn(symbol="SOLUSDT", side="SHORT", stop_loss=110), db=AsyncMock(),
                          current_user=_user())
    ex.close.assert_not_called()
    ex.set_stops.assert_not_called()


@pytest.mark.asyncio
async def test_order_normalized_and_sent(monkeypatch, ex):
    monkeypatch.setattr(t, "bot_guard", AsyncMock(return_value=None))
    body = t.OrderIn(symbol=" solusdt ", side="long", order_type="LIMIT", amount_usdt=100, price=95)
    res = await t.place_order("bybit", 7, body, db=AsyncMock(), current_user=_user())
    assert res["order_id"] == "o1"
    req = ex.place.call_args.args[0]
    assert (req.symbol, req.side, req.order_type) == ("SOLUSDT", "LONG", "limit")


@pytest.mark.asyncio
async def test_exchange_error_is_400(monkeypatch, ex):
    monkeypatch.setattr(t, "bot_guard", AsyncMock(return_value=None))
    ex.place.return_value = {"success": False, "error": "недостаточно средств"}
    with pytest.raises(HTTPException) as e:
        await t.place_order("bybit", 7, t.OrderIn(symbol="SOLUSDT", side="LONG", amount_usdt=100), db=AsyncMock(),
                            current_user=_user())
    assert e.value.status_code == 400 and "средств" in e.value.detail


@pytest.mark.asyncio
async def test_stops_validated_against_mark(monkeypatch, ex):
    monkeypatch.setattr(t, "bot_guard", AsyncMock(return_value=None))
    with pytest.raises(HTTPException) as e:
        await t.set_stops("bybit", 7, t.StopsIn(symbol="SOLUSDT", side="LONG", stop_loss=101), db=AsyncMock(),
                          current_user=_user())
    assert e.value.status_code == 400
    ex.set_stops.assert_not_called()


@pytest.mark.asyncio
async def test_bot_guard_active_bot():
    bot = MagicMock(id=3, is_active=True)
    db = AsyncMock()
    res = MagicMock()
    res.scalars.return_value.all.return_value = [bot]
    db.execute = AsyncMock(return_value=res)
    assert await t.bot_guard(db, _user(), "bybit", 7, "SOLUSDT", "LONG") is bot


@pytest.mark.asyncio
async def test_bot_guard_stopped_bot_without_position():
    bot = MagicMock(id=3, is_active=False)
    db = AsyncMock()
    bots, pos = MagicMock(), MagicMock()
    bots.scalars.return_value.all.return_value = [bot]
    pos.scalars.return_value.first.return_value = None
    db.execute = AsyncMock(side_effect=[bots, pos])
    assert await t.bot_guard(db, _user(), "bybit", 7, "SOLUSDT", "LONG") is None


@pytest.mark.asyncio
async def test_unknown_exchange_is_404():
    with pytest.raises(HTTPException) as e:
        await t._account(AsyncMock(), _user(), "binance", 1)
    assert e.value.status_code == 404


def _db():
    db = MagicMock()
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    return db


@pytest.mark.asyncio
async def test_journal_records_success(monkeypatch, ex):
    monkeypatch.setattr(t, "bot_guard", AsyncMock(return_value=None))
    db = _db()
    await t.place_order("bybit", 7, t.OrderIn(symbol="solusdt", side="long", amount_usdt=100, client_id="c1"),
                        db=db, current_user=_user())
    row = db.add.call_args.args[0]
    assert isinstance(row, t.TerminalAction)
    assert (row.action, row.symbol, row.side, row.success, row.order_id, row.client_id) == \
        ("place", "SOLUSDT", "LONG", True, "o1", "c1")
    db.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_journal_records_refusal(monkeypatch, ex):
    monkeypatch.setattr(t, "bot_guard", AsyncMock(return_value=_bot()))
    db = _db()
    with pytest.raises(HTTPException):
        await t.close_position("bybit", 7, t.CloseIn(symbol="SOLUSDT", side="SHORT", price=90), db=db,
                               current_user=_user())
    row = db.add.call_args.args[0]
    assert row.action == "close" and row.success is False and "#27" in row.error
    assert row.order_type == "limit" and row.price == 90


@pytest.mark.asyncio
async def test_journal_records_exchange_error(monkeypatch, ex):
    monkeypatch.setattr(t, "bot_guard", AsyncMock(return_value=None))
    ex.place.return_value = {"success": False, "error": "недостаточно средств"}
    db = _db()
    with pytest.raises(HTTPException):
        await t.place_order("bybit", 7, t.OrderIn(symbol="SOLUSDT", side="LONG", amount_usdt=100), db=db,
                            current_user=_user())
    row = db.add.call_args.args[0]
    assert row.success is False and row.error == "недостаточно средств"


@pytest.mark.asyncio
async def test_journal_failure_does_not_break_trading(monkeypatch, ex):
    monkeypatch.setattr(t, "bot_guard", AsyncMock(return_value=None))
    db = _db()
    db.commit = AsyncMock(side_effect=Exception("db down"))
    res = await t.place_order("bybit", 7, t.OrderIn(symbol="SOLUSDT", side="LONG", amount_usdt=100), db=db,
                              current_user=_user())
    assert res["order_id"] == "o1"
    db.rollback.assert_awaited_once()


def test_bitget_bots_bound_by_exchange_account():
    assert t._account_col("bitget") is t.Bot.exchange_account_id
    assert t._account_col("bybit") is t.Bot.bybit_account_id
    assert t._account_col("cryptorg") is t.Bot.account_id


@pytest.mark.asyncio
async def test_add_account_rejects_bad_key(monkeypatch):
    # ключ проверяет и шифрует шлюз бирж; отказ — 400, счёт не создаётся
    gw = AsyncMock(return_value={"refusal": "ключ не работает: apikey invalid", "sealed": {}, "tails": {},
                                 "equity": None})
    monkeypatch.setattr(t, "gateway_call", gw)
    db = _db()
    with pytest.raises(HTTPException) as e:
        await t.add_account(t.ExchangeAccountIn(name="main", api_key="kkkk", api_secret="ssss", passphrase="p"),
                            db=db, current_user=_user())
    assert "apikey invalid" in e.value.detail
    db.add.assert_not_called()
    assert gw.await_args.args[0] == "keys.prepare" and gw.await_args.kwargs["exchange"] == "bitget"
