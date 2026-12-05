"""Ровно один trader: аренда ключа trader:leader в Redis.

trader при старте ждёт, пока ключ свободен (SET NX PX), и продлевает аренду каждые
RENEW_EVERY_SEC. Если продлить не удалось дольше, чем живёт аренда (Redis недоступен или
ключ уже у другого), процесс немедленно завершается: торговать вдвоём хуже, чем пару минут
не торговать. Docker перезапустит контейнер, и он снова встанет в очередь за арендой.
При штатной остановке аренда отпускается сразу — новый trader при деплое не ждёт.
"""
import asyncio
import logging
import os
import socket
import time
import uuid
from typing import Callable, Optional

logger = logging.getLogger(__name__)

KEY = "trader:leader"
LEASE_MS = 15_000
RENEW_EVERY_SEC = 5
WAIT_EVERY_SEC = 2

_RENEW = """
if redis.call('get', KEYS[1]) == ARGV[1] then
  return redis.call('pexpire', KEYS[1], ARGV[2])
end
return 0
"""
_RELEASE = """
if redis.call('get', KEYS[1]) == ARGV[1] then
  return redis.call('del', KEYS[1])
end
return 0
"""


def _die():  # pragma: no cover — в тестах подменяется
    os._exit(70)


class TraderLock:
    def __init__(self, on_lost: Callable[[], None] = _die):
        self.token = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        self.on_lost = on_lost
        self._task: Optional[asyncio.Task] = None
        self._renewed_at = 0.0

    async def _redis(self):
        from app.core.redis import get_redis
        return await get_redis()

    async def try_acquire(self) -> bool:
        ok = await (await self._redis()).set(KEY, self.token, nx=True, px=LEASE_MS)
        if ok:
            self._renewed_at = time.monotonic()
        return bool(ok)

    async def acquire(self):
        """Ждать аренду; затем продлевать её в фоне."""
        waited = 0.0
        while True:
            try:
                if await self.try_acquire():
                    break
                if waited == 0 or int(waited) % 30 == 0:
                    holder = await (await self._redis()).get(KEY)
                    logger.warning(f"[TraderLock] занято ({holder}) — жду")
            except Exception as e:
                logger.error(f"[TraderLock] Redis: {e} — жду")
            await asyncio.sleep(WAIT_EVERY_SEC)
            waited += WAIT_EVERY_SEC
        logger.info(f"[TraderLock] аренда получена: {self.token}")
        self._task = asyncio.create_task(self._renew_loop())

    async def renew_once(self) -> bool:
        """True — аренда продлена; False — ключ у другого (или истёк)."""
        res = await (await self._redis()).eval(_RENEW, 1, KEY, self.token, LEASE_MS)
        if res:
            self._renewed_at = time.monotonic()
        return bool(res)

    async def _renew_loop(self):
        while True:
            await asyncio.sleep(RENEW_EVERY_SEC)
            try:
                if not await self.renew_once():
                    logger.critical("[TraderLock] аренду забрал другой trader — останавливаюсь")
                    self.on_lost()
                    return
            except asyncio.CancelledError:
                raise
            except Exception as e:
                if (time.monotonic() - self._renewed_at) * 1000 >= LEASE_MS:
                    logger.critical(f"[TraderLock] аренда истекла без продления ({e}) — останавливаюсь")
                    self.on_lost()
                    return
                logger.error(f"[TraderLock] продление не удалось: {e} — повтор")

    async def release(self):
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        try:
            await (await self._redis()).eval(_RELEASE, 1, KEY, self.token)
            logger.info("[TraderLock] аренда отпущена")
        except Exception as e:
            logger.error(f"[TraderLock] не удалось отпустить: {e}")


trader_lock = TraderLock()
