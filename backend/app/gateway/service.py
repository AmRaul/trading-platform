"""Процесс шлюза (ROLE=gateway): берёт запросы api из Redis и выполняет их (ops.handle).

- до MAX_CONCURRENT запросов одновременно (каждый ждёт биржу, а не процессор);
- просроченный запрос (api уже не ждёт) не выполняется — особенно ордер;
- gw:alive обновляется каждые ALIVE_EVERY_SEC: api отличает «шлюз лежит» от «биржа не ответила».
"""
import asyncio
import json
import logging
import time
from typing import Optional

from app.gateway.client import ALIVE_KEY, REQ_QUEUE, RES_PREFIX

logger = logging.getLogger(__name__)

MAX_CONCURRENT = 64
ALIVE_EVERY_SEC = 5
ALIVE_TTL_SEC = 15
RESULT_TTL_SEC = 60


async def process(raw: str) -> Optional[dict]:
    """Один запрос → ответ для api (или None, если запрос просрочен/битый)."""
    from app.gateway.ops import OpError, handle
    try:
        req = json.loads(raw)
        rid, op, params = req["id"], req["op"], req.get("params") or {}
    except (ValueError, KeyError, TypeError):
        logger.warning("gateway: битый запрос")
        return None
    left = float(req.get("expires", 0)) - time.time()
    if left <= 0:
        logger.warning("gateway: просроченный запрос %s пропущен", op)
        return None
    try:
        result = await asyncio.wait_for(handle(op, params), left)
        return {"id": rid, "ok": True, "result": result}
    except asyncio.TimeoutError:
        return {"id": rid, "ok": False, "error": {"code": "timeout", "message": "биржа не ответила"}}
    except OpError as e:
        return {"id": rid, "ok": False, "error": {"code": e.code, "message": e.message}}
    except Exception as e:
        logger.exception("gateway: %s failed", op)
        return {"id": rid, "ok": False, "error": {"code": "error", "message": f"{type(e).__name__}: {e}"[:300]}}


class GatewayService:
    def __init__(self):
        self._tasks = []
        self._sem = asyncio.Semaphore(MAX_CONCURRENT)

    def start(self):
        from app.gateway.streams import holder
        self._tasks = [asyncio.create_task(self._consume()), asyncio.create_task(self._alive()),
                       asyncio.create_task(holder.sweep_loop())]
        logger.info("gateway: started")

    async def stop(self):
        from app.gateway.streams import holder
        for t in self._tasks:
            t.cancel()
        await holder.close_all()

    async def _alive(self):
        from app.core.redis import get_redis
        while True:
            try:
                await (await get_redis()).set(ALIVE_KEY, "1", ex=ALIVE_TTL_SEC)
            except Exception as e:
                logger.warning("gateway: heartbeat failed: %s", e)
            await asyncio.sleep(ALIVE_EVERY_SEC)

    async def _consume(self):
        from app.core.redis import get_redis
        while True:
            try:
                r = await get_redis()
                got = await r.brpop([REQ_QUEUE], timeout=5)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.warning("gateway: redis: %s", e)
                await asyncio.sleep(1)
                continue
            if got:
                await self._sem.acquire()
                asyncio.create_task(self._run(got[1]))

    async def _run(self, raw: str):
        from app.core.redis import get_redis
        try:
            res = await process(raw)
            if res:
                r = await get_redis()
                key = RES_PREFIX + res["id"]
                await r.rpush(key, json.dumps(res))
                await r.expire(key, RESULT_TTL_SEC)
        except Exception:
            logger.exception("gateway: reply failed")
        finally:
            self._sem.release()


gateway_service = GatewayService()
