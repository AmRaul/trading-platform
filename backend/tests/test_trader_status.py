"""Этап 1 разделения trader / API: статус trader через Redis и пересылка событий."""
import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core.config import settings
from app.services import trader_status as ts


class FakeRedis:
    def __init__(self):
        self.kv, self.ttl, self.published = {}, {}, []

    async def get(self, k):
        return self.kv.get(k)

    async def set(self, k, v, ex=None):
        self.kv[k], self.ttl[k] = v, ex

    async def publish(self, ch, msg):
        self.published.append((ch, msg))


@pytest.fixture
def redis(monkeypatch):
    r = FakeRedis()
    import app.core.redis as core_redis
    monkeypatch.setattr(core_redis, "get_redis", AsyncMock(return_value=r))
    return r


def _status(now):
    return ts.TraderStatus(
        alive=True, ts_ms=now, scheduler_running=True, scheduler_started_ms=now - 60_000, listener_alive=True,
        registered_bots={3, 7}, last_tick_ms={"SOLUSDT": now - 1000}, fallback_tick_ms={"ETHUSDT": now - 500},
        signal_last_result={7: {"checked_at_ms": now, "reason": "нет пробоя"}},
        exchange_issues={3: ["биржа не подтвердила закрытие"]},
    )


def test_roundtrip_keeps_int_bot_ids():
    now = 1_700_000_000_000
    back = ts.TraderStatus.from_dict(json.loads(json.dumps(_status(now).to_dict())), now + 1000)
    assert back == _status(now)


def test_stale_snapshot_means_trader_down():
    now = 1_700_000_000_000
    back = ts.TraderStatus.from_dict(_status(now).to_dict(), now + ts.STALE_MS + 1)
    assert back.alive is False and not back.registered_bots and not back.scheduler_running


@pytest.mark.asyncio
async def test_api_role_reads_status_from_redis(monkeypatch, redis):
    import time
    monkeypatch.setattr(settings, "ROLE", "api")
    assert (await ts.current_status()).alive is False  # trader ещё ничего не положил
    now = int(time.time() * 1000)
    redis.kv[ts.STATUS_KEY] = json.dumps(_status(now).to_dict())
    st = await ts.current_status()
    assert st.alive and st.registered_bots == {3, 7} and st.exchange_issues[3]


@pytest.mark.asyncio
async def test_trader_publishes_snapshot_with_ttl(monkeypatch, redis):
    monkeypatch.setattr(ts, "local_snapshot", lambda now_ms=None: _status(1_700_000_000_000))
    await ts.StatusPublisher().publish_once()
    assert json.loads(redis.kv[ts.STATUS_KEY])["registered_bots"] == [3, 7]
    assert redis.ttl[ts.STATUS_KEY] == ts.STATUS_TTL_SEC


@pytest.mark.asyncio
async def test_events_go_to_redis_only_in_trader_role(monkeypatch, redis):
    from app.adapters import websocket_publisher as wp
    manager = MagicMock(broadcast_event=AsyncMock())
    monkeypatch.setattr(wp, "_manager", manager)
    import app.services.telegram_notifier as tn
    monkeypatch.setattr(tn.notifier, "notify", MagicMock())

    monkeypatch.setattr(settings, "ROLE", "trader")
    await wp.WebSocketPublisherAdapter().publish("position_opened", {"bot_id": 5, "price": 1.5})
    assert redis.published == [(ts.EVENTS_CHANNEL, json.dumps(
        {"type": "position_opened", "data": {"bot_id": 5, "price": 1.5}}))]
    manager.broadcast_event.assert_not_awaited()

    monkeypatch.setattr(settings, "ROLE", "all")
    await wp.WebSocketPublisherAdapter().publish("position_opened", {"bot_id": 5})
    manager.broadcast_event.assert_awaited_once_with("position_opened", {"bot_id": 5})
    assert len(redis.published) == 1


@pytest.mark.asyncio
async def test_relay_forwards_event_to_browsers(monkeypatch):
    import app.services.websocket as wsmod
    monkeypatch.setattr(wsmod.manager, "broadcast_event", AsyncMock())
    await ts.EventRelay().handle(json.dumps({"type": "trailing_stop_moved", "data": {"bot_id": 9}}))
    wsmod.manager.broadcast_event.assert_awaited_once_with("trailing_stop_moved", {"bot_id": 9})


def test_unknown_role_rejected(monkeypatch):
    from app.core.role import role
    monkeypatch.setattr(settings, "ROLE", "both")
    with pytest.raises(ValueError):
        role()
