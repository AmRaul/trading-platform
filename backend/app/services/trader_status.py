"""Статус trader для API: кто из ботов подписан на цены, когда были тики, результаты
проверки сигналов, проблемы исполнения, жив ли планировщик и слушатель цен.

trader раз в PUBLISH_EVERY_SEC кладёт снимок в Redis (ключ живёт STATUS_TTL_SEC). API в роли
`api` читает его оттуда; в роли `all` снимок берётся из памяти этого же процесса — поведение
как до разделения. Снимок старше STALE_MS — trader считается упавшим: ботов никто не ведёт.

События ботов (вход, добор, стоп сдвинулся) trader в роли `trader` шлёт в канал EVENTS_CHANNEL,
API пересылает их в WebSocket браузеров (EventRelay).
"""
import asyncio
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

from app.core.role import runs_trader

logger = logging.getLogger(__name__)

STATUS_KEY = "trader:status"
STATUS_TTL_SEC = 15
PUBLISH_EVERY_SEC = 2
STALE_MS = 10_000
EVENTS_CHANNEL = "trader:events"


@dataclass
class TraderStatus:
    alive: bool
    ts_ms: int = 0
    scheduler_running: bool = False
    scheduler_started_ms: Optional[int] = None
    listener_alive: bool = False
    registered_bots: Set[int] = field(default_factory=set)
    last_tick_ms: Dict[str, int] = field(default_factory=dict)
    fallback_tick_ms: Dict[str, int] = field(default_factory=dict)
    signal_last_result: Dict[int, dict] = field(default_factory=dict)
    exchange_issues: Dict[int, List[str]] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "ts_ms": self.ts_ms,
            "scheduler_running": self.scheduler_running,
            "scheduler_started_ms": self.scheduler_started_ms,
            "listener_alive": self.listener_alive,
            "registered_bots": sorted(self.registered_bots),
            "last_tick_ms": self.last_tick_ms,
            "fallback_tick_ms": self.fallback_tick_ms,
            "signal_last_result": {str(k): v for k, v in self.signal_last_result.items()},
            "exchange_issues": {str(k): v for k, v in self.exchange_issues.items()},
        }

    @classmethod
    def from_dict(cls, d: dict, now_ms: int) -> "TraderStatus":
        ts = int(d.get("ts_ms") or 0)
        if now_ms - ts > STALE_MS:
            return cls.down()
        return cls(
            alive=True, ts_ms=ts,
            scheduler_running=bool(d.get("scheduler_running")),
            scheduler_started_ms=d.get("scheduler_started_ms"),
            listener_alive=bool(d.get("listener_alive")),
            registered_bots={int(x) for x in d.get("registered_bots") or []},
            last_tick_ms={k: int(v) for k, v in (d.get("last_tick_ms") or {}).items()},
            fallback_tick_ms={k: int(v) for k, v in (d.get("fallback_tick_ms") or {}).items()},
            signal_last_result={int(k): v for k, v in (d.get("signal_last_result") or {}).items()},
            exchange_issues={int(k): list(v) for k, v in (d.get("exchange_issues") or {}).items()},
        )

    @classmethod
    def down(cls) -> "TraderStatus":
        return cls(alive=False)


def local_snapshot(now_ms: Optional[int] = None) -> TraderStatus:
    """Снимок из памяти этого процесса (он и есть trader)."""
    from app.services import exchange_issues
    from app.services.signal_scheduler import signal_scheduler
    from app.services.websocket import price_stream_manager as psm
    return TraderStatus(
        alive=True,
        ts_ms=now_ms or int(time.time() * 1000),
        scheduler_running=signal_scheduler.running,
        scheduler_started_ms=signal_scheduler.started_ms,
        listener_alive=psm.listener_alive,
        registered_bots=set(psm.registered_bots),
        last_tick_ms=dict(psm.last_tick_ms),
        fallback_tick_ms=dict(psm.fallback_tick_ms),
        signal_last_result=dict(signal_scheduler.last_result),
        exchange_issues=exchange_issues.all_issues(),
    )


async def current_status() -> TraderStatus:
    """Статус trader: свой — из памяти, чужой — из Redis."""
    now_ms = int(time.time() * 1000)
    if runs_trader():
        return local_snapshot(now_ms)
    try:
        from app.core.redis import get_redis
        raw = await (await get_redis()).get(STATUS_KEY)
    except Exception as e:
        logger.error(f"[TraderStatus] Redis: {e}")
        return TraderStatus.down()
    if not raw:
        return TraderStatus.down()
    try:
        return TraderStatus.from_dict(json.loads(raw), now_ms)
    except Exception as e:
        logger.error(f"[TraderStatus] bad snapshot: {e}")
        return TraderStatus.down()


class StatusPublisher:
    """trader: снимок в Redis раз в PUBLISH_EVERY_SEC."""

    def __init__(self):
        self._task: Optional[asyncio.Task] = None

    def start(self):
        if not self._task:
            self._task = asyncio.create_task(self._loop())

    async def stop(self):
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def publish_once(self):
        from app.core.redis import get_redis
        payload = json.dumps(local_snapshot().to_dict())
        await (await get_redis()).set(STATUS_KEY, payload, ex=STATUS_TTL_SEC)

    async def _loop(self):
        while True:
            try:
                await self.publish_once()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.error(f"[TraderStatus] publish failed: {e}")
            await asyncio.sleep(PUBLISH_EVERY_SEC)


async def publish_event(event_type: str, data: dict) -> None:
    """trader → API: событие бота для браузеров."""
    from app.core.redis import get_redis
    await (await get_redis()).publish(EVENTS_CHANNEL, json.dumps({"type": event_type, "data": data}, default=str))


class EventRelay:
    """API: события из канала trader — в WebSocket браузеров. Переподключается при обрыве Redis."""

    def __init__(self):
        self._task: Optional[asyncio.Task] = None

    def start(self):
        if not self._task:
            self._task = asyncio.create_task(self._loop())

    async def stop(self):
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def handle(self, raw: str):
        from app.services.websocket import manager
        msg = json.loads(raw)
        await manager.broadcast_event(msg["type"], msg.get("data") or {})

    async def _loop(self):
        from app.core.redis import get_redis
        delay = 1
        while True:
            pubsub = None
            try:
                pubsub = (await get_redis()).pubsub()
                await pubsub.subscribe(EVENTS_CHANNEL)
                delay = 1
                async for message in pubsub.listen():
                    if message.get("type") != "message":
                        continue
                    try:
                        await self.handle(message["data"])
                    except Exception as e:
                        logger.error(f"[EventRelay] bad event: {e}")
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.error(f"[EventRelay] lost Redis: {e} — reconnect in {delay}s")
            finally:
                if pubsub is not None:
                    try:
                        await pubsub.close()
                    except Exception:
                        pass
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)


status_publisher = StatusPublisher()
event_relay = EventRelay()
