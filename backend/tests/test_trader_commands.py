"""Этап 2 разделения trader / API: команды через Redis Stream."""
import asyncio
import json
import time
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core.config import settings
from app.services import trader_commands as tc


class FakeRedis:
    """Поток, группа и списки ответов — ровно то, что использует trader_commands."""

    def __init__(self):
        self.stream, self.acked, self.lists, self.n = [], [], {}, 0

    async def xadd(self, stream, fields, maxlen=None, approximate=None):
        self.n += 1
        self.stream.append((f"{self.n}-0", dict(fields)))

    async def xack(self, stream, group, msg_id):
        self.acked.append(msg_id)

    async def rpush(self, key, v):
        self.lists.setdefault(key, []).append(v)

    async def expire(self, key, ttl):
        pass

    async def blpop(self, key, timeout):
        for _ in range(200):
            if self.lists.get(key):
                return key, self.lists[key].pop(0)
            await asyncio.sleep(0.005)
        return None


@pytest.fixture
def redis(monkeypatch):
    r = FakeRedis()
    import app.core.redis as core_redis
    monkeypatch.setattr(core_redis, "get_redis", AsyncMock(return_value=r))
    return r


@pytest.fixture
def handlers(monkeypatch):
    calls = []

    def make(name, result):
        async def h(bot_id, args):
            calls.append((name, bot_id, args))
            return result
        return h
    monkeypatch.setattr(tc, "HANDLERS", {
        "entry": make("entry", {"success": True, "price": 101.5}),
        "close": make("close", {"success": True}),
        "position_flags": make("position_flags", {"success": True, "applied": True}),
    })
    monkeypatch.setattr(tc, "EXPIRING", {"entry"})
    return calls


@pytest.mark.asyncio
async def test_role_all_executes_in_process(monkeypatch, redis, handlers):
    monkeypatch.setattr(settings, "ROLE", "all")
    assert await tc.send("entry", 5, {"account_balance": 0}) == {"success": True, "price": 101.5}
    assert handlers == [("entry", 5, {"account_balance": 0})] and redis.stream == []


@pytest.mark.asyncio
async def test_api_role_roundtrip_through_stream(monkeypatch, redis, handlers):
    monkeypatch.setattr(settings, "ROLE", "api")
    consumer = tc.CommandConsumer()

    async def trader():
        while not redis.stream:
            await asyncio.sleep(0.005)
        msg_id, fields = redis.stream[0]
        await consumer.handle(redis, msg_id, fields)

    t = asyncio.create_task(trader())
    res = await tc.send("entry", 5, {"account_balance": 0})
    await t
    assert res == {"success": True, "price": 101.5}
    assert handlers == [("entry", 5, {"account_balance": 0})]
    assert redis.acked == ["1-0"]


@pytest.mark.asyncio
async def test_expired_entry_is_not_executed(redis, handlers):
    now = int(time.time() * 1000)
    fields = {"id": "x", "type": "entry", "bot_id": "5", "args": "{}", "created_ms": str(now - 60_000),
              "expires_ms": str(now - 30_000), "reply": "1"}
    await tc.CommandConsumer().handle(redis, "7-0", fields)
    assert handlers == []
    reply = json.loads(redis.lists[tc.REPLY_KEY.format(id="x")][0])
    assert reply["success"] is False and reply["expired"] is True
    assert redis.acked == ["7-0"]


@pytest.mark.asyncio
async def test_close_never_expires(monkeypatch, redis, handlers):
    monkeypatch.setattr(settings, "ROLE", "api")
    await tc.send("close", 5, wait=False)
    _, fields = redis.stream[0]
    assert fields["expires_ms"] == "" and fields["reply"] == ""
    await tc.CommandConsumer().handle(redis, "1-0", fields)
    assert handlers == [("close", 5, {})]
    assert redis.lists == {}  # ответ никто не ждёт — не пишем


@pytest.mark.asyncio
async def test_no_reply_is_timeout(monkeypatch, redis, handlers):
    monkeypatch.setattr(settings, "ROLE", "api")
    monkeypatch.setattr(tc, "REPLY_TIMEOUT_SEC", 0)
    res = await tc.send("entry", 5)
    assert res["success"] is False and res["timeout"] is True and "протухнет" in res["error"]


@pytest.mark.asyncio
async def test_same_bot_commands_run_one_at_a_time(monkeypatch):
    order = []

    async def slow(bot_id, args):
        order.append(("start", args["n"]))
        await asyncio.sleep(0.02)
        order.append(("end", args["n"]))
        return {"success": True}
    monkeypatch.setattr(tc, "HANDLERS", {"close": slow})
    await asyncio.gather(tc.execute("close", 9, {"n": 1}), tc.execute("close", 9, {"n": 2}))
    assert order == [("start", 1), ("end", 1), ("start", 2), ("end", 2)]


@pytest.mark.asyncio
async def test_handler_error_becomes_failed_reply(monkeypatch):
    async def boom(bot_id, args):
        raise RuntimeError("биржа недоступна")
    monkeypatch.setattr(tc, "HANDLERS", {"close": boom})
    assert await tc.execute("close", 1, {}) == {"success": False, "error": "биржа недоступна"}


@pytest.mark.asyncio
async def test_position_flags_updates_live_engine(monkeypatch):
    import app.services.websocket as wsmod
    pos = MagicMock(id=11, is_bot_managed=True, trailing_enabled=True, current_sl=10.0)
    monkeypatch.setattr(wsmod.price_stream_manager, "strategy_engines", {4: MagicMock(position=pos)})
    res = await tc._position_flags(4, {"position_id": 11, "trailing_enabled": False, "current_sl": 9.5})
    assert res == {"success": True, "applied": True}
    assert pos.trailing_enabled is False and pos.current_sl == 9.5 and pos.is_bot_managed is True
    assert (await tc._position_flags(4, {"position_id": 99, "is_bot_managed": False}))["applied"] is False


@pytest.mark.asyncio
async def test_bot_deleted_stops_live_engine(monkeypatch):
    import app.services.websocket as wsmod
    import app.services.telegram_notifier as tn
    unreg = MagicMock()
    monkeypatch.setattr(wsmod.price_stream_manager, "unregister_strategy", unreg)
    monkeypatch.setattr(tn.notifier, "forget", MagicMock())
    assert (await tc._bot_deleted(12, {}))["success"] is True
    unreg.assert_called_once_with(12)
