"""Шлюз бирж: ключи бирж расшифровываются только в нём, api шлёт запросы через Redis."""
import asyncio
import json
import pathlib
import sys
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from cryptography.fernet import Fernet

from app.core import encryption
from app.gateway import client, ops, service


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setattr(encryption.settings, "ENCRYPTION_KEY", Fernet.generate_key().decode())


def _acc(**kw):
    return SimpleNamespace(**{"id": 3, "user_id": 1, "testnet": False, "passphrase": None, **kw})


# ---------- api не расшифровывает ----------

def test_api_code_has_no_decryption():
    """У api нет ENCRYPTION_KEY: ни один роут не должен шифровать/расшифровывать сам."""
    root = pathlib.Path(__file__).resolve().parents[1] / "app" / "api"
    offenders = [str(p.relative_to(root)) for p in root.rglob("*.py")
                 if "core.encryption" in p.read_text() or "build_executor" in p.read_text()]
    assert offenders == []


# ---------- запросы ----------

async def test_expired_request_is_not_executed(monkeypatch):
    handle = AsyncMock()
    monkeypatch.setattr(ops, "handle", handle)
    raw = json.dumps({"id": "r1", "op": "adapter.call", "params": {"method": "place"}, "expires": time.time() - 1})
    assert await service.process(raw) is None
    handle.assert_not_called()   # запоздалый ордер на биржу не уходит


async def test_process_maps_errors(monkeypatch):
    async def boom(op, params):
        raise ops.OpError("not_found", "Аккаунт не найден")
    monkeypatch.setattr(ops, "handle", boom)
    raw = json.dumps({"id": "r1", "op": "x", "params": {}, "expires": time.time() + 5})
    assert (await service.process(raw))["error"] == {"code": "not_found", "message": "Аккаунт не найден"}

    async def slow(op, params):
        await asyncio.sleep(1)
    monkeypatch.setattr(ops, "handle", slow)
    raw = json.dumps({"id": "r2", "op": "x", "params": {}, "expires": time.time() + 0.05})
    assert (await service.process(raw))["error"]["code"] == "timeout"


async def test_only_whitelisted_methods():
    for kind, method in (("terminal", "_ex"), ("terminal", "api_key"), ("reader", "place"), ("bot", "close")):
        with pytest.raises(ops.OpError) as e:
            await ops.adapter_call(kind, "bybit", 3, 1, method, [], {})
        assert e.value.code == "forbidden"


async def test_adapter_call_rebuilds_order_and_returns_json(monkeypatch):
    seen = {}

    class Fake:
        async def place(self, req):
            seen["req"] = req
            return {"success": True, "order_id": "o1"}
    monkeypatch.setattr(ops, "_load", AsyncAsync(_acc()))
    monkeypatch.setattr(ops, "build_terminal", lambda exchange, acc: Fake())
    from app.domain.terminal.orders import OrderRequest
    ex = client.RemoteAdapter("terminal", "bybit", 3, 1)
    res = await ex.place(OrderRequest(symbol="SOLUSDT", side="LONG", order_type="market", amount_usdt=100,
                                      leverage=3))
    assert res == {"success": True, "order_id": "o1"}
    assert isinstance(seen["req"], OrderRequest) and seen["req"].amount_usdt == 100


class AsyncAsync:
    """Подмена _load: (db, exchange, account_id, user_id) → счёт; чужой — not_found."""
    def __init__(self, acc):
        self.acc = acc

    async def __call__(self, db, exchange, account_id, user_id):
        if user_id != self.acc.user_id or account_id != self.acc.id:
            raise ops.OpError("not_found", "Аккаунт не найден")
        return self.acc


async def test_foreign_account_not_found(monkeypatch):
    monkeypatch.setattr(ops, "_load", AsyncAsync(_acc()))
    with pytest.raises(client.GatewayError) as e:
        await client.RemoteAdapter("terminal", "bybit", 3, 2).open_positions()
    assert e.value.code == "not_found"


# ---------- ключи ----------

async def test_new_bybit_key_checked_and_sealed(monkeypatch, key):
    refusal = AsyncMock(return_value=None)
    monkeypatch.setattr("app.application.key_check.bybit_key_refusal", refusal)
    res = await ops.keys_prepare("bybit", 1, {"api_key": " KEY123456789 ", "api_secret": "SECRET"}, testnet=False)
    refusal.assert_awaited_once_with("KEY123456789", "SECRET", False)
    assert res["refusal"] is None
    assert encryption.decrypt(res["sealed"]["api_key"]) == "KEY123456789"
    assert encryption.decrypt(res["sealed"]["api_secret"]) == "SECRET"
    assert res["tails"]["api_key"] == "23456789"
    assert "SECRET" not in json.dumps(res)   # открытый ключ из шлюза не выходит


async def test_refused_key_not_sealed(monkeypatch, key):
    monkeypatch.setattr("app.application.key_check.bybit_key_refusal", AsyncMock(return_value="есть вывод"))
    res = await ops.keys_prepare("bybit", 1, {"api_key": "K", "api_secret": "S"}, testnet=False)
    assert res["refusal"] == "есть вывод" and res["sealed"] == {}


async def test_changed_secret_checked_with_stored_key(monkeypatch, key):
    stored = _acc(api_key=encryption.encrypt("OLDKEY"), api_secret=encryption.encrypt("OLDSECRET"))
    monkeypatch.setattr(ops, "_load", AsyncAsync(stored))
    refusal = AsyncMock(return_value=None)
    monkeypatch.setattr("app.application.key_check.bybit_key_refusal", refusal)
    res = await ops.keys_prepare("bybit", 1, {"api_key": None, "api_secret": "NEWSECRET"}, account_id=3)
    refusal.assert_awaited_once_with("OLDKEY", "NEWSECRET", False)
    assert set(res["sealed"]) == {"api_secret"}


async def test_cryptorg_webhook_only_change_not_checked(monkeypatch, key):
    stored = _acc(webhook_url=encryption.encrypt("https://hook/old"), api_key=None, api_secret=None)
    monkeypatch.setattr(ops, "_load", AsyncAsync(stored))
    refusal = AsyncMock()
    monkeypatch.setattr("app.application.key_check.bybit_key_refusal", refusal)
    res = await ops.keys_prepare("cryptorg", 1, {"webhook_url": "https://hook/new-12345678"}, account_id=3)
    refusal.assert_not_called()
    assert res["tails"]["webhook_url"] == "12345678"


async def test_tails_only_for_key_or_webhook(monkeypatch, key):
    monkeypatch.setattr(ops, "_load", AsyncAsync(_acc(api_key=encryption.encrypt("ABCDEFGHIJKL"))))
    assert await ops.keys_tails(1, [{"exchange": "bybit", "account_id": 3, "field": "api_key"},
                                    {"exchange": "bybit", "account_id": 99, "field": "api_key"}]) == ["EFGHIJKL", ""]
    with pytest.raises(ops.OpError):
        await ops.keys_tails(1, [{"exchange": "bybit", "account_id": 3, "field": "api_secret"}])


# ---------- через Redis (роль api) ----------

class FakeRedis:
    def __init__(self, alive=True):
        self.lists, self.alive = {}, alive

    async def lpush(self, k, v):
        self.lists.setdefault(k, []).insert(0, v)

    async def rpush(self, k, v):
        self.lists.setdefault(k, []).append(v)

    async def blpop(self, keys, timeout=0):
        for _ in range(int(timeout * 20) or 1):
            for k in keys:
                if self.lists.get(k):
                    return k, self.lists[k].pop(0)
            await asyncio.sleep(0.05)
        return None

    async def brpop(self, keys, timeout=0):
        for k in keys:
            if self.lists.get(k):
                return k, self.lists[k].pop()
        await asyncio.sleep(0.01)
        return None

    async def expire(self, k, ttl):
        pass

    async def exists(self, k):
        return 1 if self.alive else 0


async def test_remote_call_roundtrip_through_redis(monkeypatch):
    r = FakeRedis()
    monkeypatch.setattr(sys.modules["app.core.redis"], "get_redis", AsyncMock(return_value=r))
    monkeypatch.setattr(client, "remote", lambda: True)

    async def fake_handle(op, params):
        return {"pong": params["x"]}
    monkeypatch.setattr(ops, "handle", fake_handle)

    async def gateway_once():
        while True:
            got = await r.brpop([client.REQ_QUEUE])
            if got:
                res = await service.process(got[1])
                await r.rpush(client.RES_PREFIX + res["id"], json.dumps(res))
                return
    worker = asyncio.create_task(gateway_once())
    assert await client.call("ping", timeout=2, x=5) == {"pong": 5}
    await worker


async def test_gateway_down_reported_as_unavailable(monkeypatch):
    monkeypatch.setattr(sys.modules["app.core.redis"], "get_redis", AsyncMock(return_value=FakeRedis(alive=False)))
    monkeypatch.setattr(client, "remote", lambda: True)
    with pytest.raises(client.GatewayUnavailable):
        await client.call("ping", timeout=0.1)


async def test_new_stream_does_not_report_stale_status(monkeypatch):
    from app.gateway import streams

    async def never(*a):
        await asyncio.sleep(10)
    monkeypatch.setattr(streams, "run_local", never)
    h = streams.StreamHolder()
    assert (await h.hold("bybit", 1, 1))["live"] is None    # только создан — статус придёт сообщением
    assert (await h.hold("bybit", 1, 1))["live"] is False
    with pytest.raises(ValueError):
        await h.hold("bybit", 1, 2)                          # чужой счёт к чужому потоку не подцепить
    await h.close_all()
