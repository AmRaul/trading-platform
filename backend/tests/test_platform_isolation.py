"""Пользователь платформы не может торговать чужими деньгами и забивать общий поток цен.

- бот Cryptorg без своего счёта шёл бы на общий адрес из настроек сервера (счёт владельца) —
  так можно только админу;
- подписка на цену по WebSocket — только настоящие монеты и не больше MAX_PRICE_SUBS на подключение.
"""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

import app.api.deps as deps
import app.api.routes.bots as bots
import app.api.routes.websocket as ws
import app.application.market_symbols as market_symbols
from app.adapters import executor_factory
from app.adapters.cryptorg_executor import CryptorgExecutorAdapter

ADMIN = "raul"


@pytest.fixture(autouse=True)
def admin_name(monkeypatch):
    monkeypatch.setattr(deps.settings, "ADMIN_USERNAME", ADMIN)


def user(name: str, uid: int = 1):
    return SimpleNamespace(id=uid, username=name)


# ---------- бот Cryptorg без счёта ----------

def test_cryptorg_bot_without_account_is_refused_for_other_users():
    with pytest.raises(HTTPException) as e:
        bots.require_cryptorg_account(user("friend", 2), "cryptorg", None)
    assert e.value.status_code == 400


def test_cryptorg_bot_without_account_is_allowed_for_admin():
    bots.require_cryptorg_account(user(ADMIN), "cryptorg", None)


def test_cryptorg_bot_with_own_account_and_other_exchanges_pass():
    bots.require_cryptorg_account(user("friend", 2), "cryptorg", 7)
    bots.require_cryptorg_account(user("friend", 2), "paper", None)


@pytest.mark.asyncio
async def test_create_bot_validation_refuses_cryptorg_without_account():
    with pytest.raises(HTTPException) as e:
        await bots.validate_bot_accounts(AsyncMock(), user("friend", 2), "cryptorg", None, None)
    assert e.value.status_code == 400


def _db_with_owner(owner):
    db = AsyncMock()
    db.get = AsyncMock(return_value=owner)
    return db


@pytest.mark.asyncio
async def test_executor_refuses_shared_cryptorg_address_for_other_users_bot():
    bot = SimpleNamespace(id=50, exchange="cryptorg", account_id=None, user_id=2)
    with pytest.raises(ValueError):
        await executor_factory.build_executor(bot, _db_with_owner(user("friend", 2)))


@pytest.mark.asyncio
async def test_executor_keeps_shared_cryptorg_address_for_admin_bots():
    bot = SimpleNamespace(id=27, exchange="cryptorg", account_id=None, user_id=1)
    ex = await executor_factory.build_executor(bot, _db_with_owner(user(ADMIN)))
    assert isinstance(ex, CryptorgExecutorAdapter)


def test_cryptorg_executor_needs_a_client():
    with pytest.raises(ValueError):
        CryptorgExecutorAdapter()


# ---------- подписка на цену ----------

class FakeManager:
    def __init__(self):
        self.price_subscribers = {}

    def price_subscription_count(self, websocket):
        return sum(1 for subs in self.price_subscribers.values() if websocket in subs)


@pytest.fixture
def manager(monkeypatch):
    m = FakeManager()
    monkeypatch.setattr(ws, "manager", m)
    return m


def listed_returns(monkeypatch, value):
    monkeypatch.setattr(market_symbols, "listed", AsyncMock(return_value=value))


@pytest.mark.asyncio
@pytest.mark.parametrize("raw", [None, 123, "", "BTC", "btc-usdt", "../etc", "A" * 40 + "USDT", "BTCUSDC"])
async def test_price_symbol_rejects_garbage(manager, monkeypatch, raw):
    listed_returns(monkeypatch, {"BTCUSDT"})
    assert await ws.price_symbol(raw, MagicMock()) is None


@pytest.mark.asyncio
async def test_price_symbol_accepts_listed_coin_normalized(manager, monkeypatch):
    listed_returns(monkeypatch, {"BTCUSDT"})
    assert await ws.price_symbol(" btcusdt ", MagicMock()) == "BTCUSDT"


@pytest.mark.asyncio
async def test_price_symbol_rejects_unlisted_coin(manager, monkeypatch):
    listed_returns(monkeypatch, {"BTCUSDT"})
    assert await ws.price_symbol("FAKE123USDT", MagicMock()) is None


@pytest.mark.asyncio
async def test_price_symbol_falls_back_to_format_when_list_unavailable(manager, monkeypatch):
    listed_returns(monkeypatch, None)
    assert await ws.price_symbol("NEWCOINUSDT", MagicMock()) == "NEWCOINUSDT"


@pytest.mark.asyncio
async def test_price_symbol_limit_per_connection(manager, monkeypatch):
    listed_returns(monkeypatch, None)
    conn, other = object(), object()
    for i in range(ws.MAX_PRICE_SUBS):
        manager.price_subscribers[f"C{i}USDT"] = {conn}
    assert await ws.price_symbol("BTCUSDT", conn) is None          # лимит исчерпан
    assert await ws.price_symbol("C0USDT", conn) == "C0USDT"       # уже подписан — не новая подписка
    assert await ws.price_symbol("BTCUSDT", other) == "BTCUSDT"    # у другого подключения свой лимит
