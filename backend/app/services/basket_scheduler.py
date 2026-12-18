"""
BasketScheduler — раз в минуту смотрит корзины (bot_type=basket, state BASKET):
  - пришло время ребалансировки (runtime_state.next_rebalance_ms) — пересчитать рейтинг и
    переложить ноги (BasketRunner.rebalance);
  - иначе раз в MARK_INTERVAL_SEC — обновить нереализованный PnL ног в Redis для списка ботов.

Работает в trader. Ребалансировка и ручное закрытие (команда close) идут под одной блокировкой
бота (trader_commands._bot_locks) — не пересекаются.
"""
import asyncio
import logging
import time
from typing import Dict

from sqlalchemy import select

from app.core.database import AsyncSessionLocal

logger = logging.getLogger(__name__)

MARK_INTERVAL_SEC = 300


class BasketScheduler:
    def __init__(self):
        self._task: asyncio.Task | None = None
        self._last_mark: Dict[int, float] = {}
        self.started_ms: int | None = None

    @property
    def running(self) -> bool:
        return bool(self._task and not self._task.done())

    def start(self):
        if not self._task or self._task.done():
            self.started_ms = int(time.time() * 1000)
            self._task = asyncio.create_task(self._loop())

    async def stop(self):
        if self._task:
            self._task.cancel()

    async def _loop(self):
        logger.info("[BasketScheduler] started")
        while True:
            try:
                await asyncio.sleep(60 - time.time() % 60 + 10)
                await self.run_once(int(time.time() * 1000))
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"[BasketScheduler] tick error: {e}", exc_info=True)

    async def run_once(self, now_ms: int):
        from app.models import Bot
        async with AsyncSessionLocal() as db:
            ids = (await db.execute(select(Bot.id).where(Bot.state == "BASKET"))).scalars().all()
        for bot_id in ids:
            try:
                await self._bot(bot_id, now_ms)
            except Exception as e:
                logger.error(f"[BasketScheduler] bot={bot_id} failed: {e}", exc_info=True)

    async def _bot(self, bot_id: int, now_ms: int):
        from app.services.strategy import StrategyEngine
        from app.services.trader_commands import _bot_locks
        lock = _bot_locks.setdefault(bot_id, asyncio.Lock())
        async with lock:
            async with AsyncSessionLocal() as db:
                engine = StrategyEngine(bot_id, db)
                await engine.initialize()
                runner = engine.basket
                if runner is None:
                    return
                if runner.due(now_ms):
                    res = await runner.rebalance(now_ms)
                    logger.info(f"[BasketScheduler] bot={bot_id} rebalance → {res}")
                    self._last_mark[bot_id] = time.time()
                elif time.time() - self._last_mark.get(bot_id, 0) >= MARK_INTERVAL_SEC:
                    await runner.publish_marks()
                    self._last_mark[bot_id] = time.time()


basket_scheduler = BasketScheduler()
