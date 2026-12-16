"""Вызов шлюза бирж из api.

ROLE=api: запрос в Redis-список gw:req, ответ — в gw:res:<id> (BLPOP с таймаутом).
Другие роли (all — локально и в тестах, gateway, trader) держат ключ сами: операция выполняется
прямо в процессе, тем же кодом.
"""
import asyncio
import json
import time
import uuid
from typing import Any, Optional

from app.core.role import role

REQ_QUEUE = "gw:req"
RES_PREFIX = "gw:res:"
ALIVE_KEY = "gw:alive"
DEFAULT_TIMEOUT_SEC = 30


class GatewayError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


class GatewayUnavailable(GatewayError):
    def __init__(self, message: str = "шлюз бирж не отвечает — попробуйте через минуту"):
        super().__init__("unavailable", message)


def remote() -> bool:
    return role() == "api"


async def call(op: str, timeout: float = DEFAULT_TIMEOUT_SEC, **params) -> Any:
    if not remote():
        from app.gateway.ops import OpError, handle
        try:
            return await handle(op, params)
        except OpError as e:
            raise GatewayError(e.code, e.message)
    return await _call_remote(op, params, timeout)


async def _call_remote(op: str, params: dict, timeout: float) -> Any:
    from app.core.redis import get_redis
    r = await get_redis()
    rid = uuid.uuid4().hex
    # expires — после этого момента шлюз запрос не выполняет: api уже не ждёт ответа, а запоздалый
    # ордер на бирже хуже, чем ошибка «шлюз не ответил»
    await r.lpush(REQ_QUEUE, json.dumps({"id": rid, "op": op, "params": params, "expires": time.time() + timeout}))
    got = await r.blpop([RES_PREFIX + rid], timeout=max(1, int(timeout + 1)))
    if not got:
        # запрос мог не дойти до шлюза — он сам выбросит его по сроку
        raise asyncio.TimeoutError() if await r.exists(ALIVE_KEY) else GatewayUnavailable()
    res = json.loads(got[1])
    if res.get("ok"):
        return res.get("result")
    err = res.get("error") or {}
    if err.get("code") == "timeout":
        raise asyncio.TimeoutError()
    raise GatewayError(err.get("code", "error"), err.get("message", "ошибка шлюза"))


class RemoteAdapter:
    """Адаптер счёта, методы которого выполняет шлюз: await ex.open_positions() → adapter.call."""

    def __init__(self, kind: str, exchange: str, account_id: Optional[int], user_id: int,
                 bot_id: Optional[int] = None, timeout: float = DEFAULT_TIMEOUT_SEC):
        self._kind, self._exchange, self._account_id = kind, exchange, account_id
        self._user_id, self._bot_id, self._timeout = user_id, bot_id, timeout

    def __getattr__(self, method: str):
        if method.startswith("_"):
            raise AttributeError(method)

        async def invoke(*args, **kwargs):
            from app.gateway.ops import jsonable
            return await call("adapter.call", timeout=self._timeout, kind=self._kind, exchange=self._exchange,
                              account_id=self._account_id, user_id=self._user_id, bot_id=self._bot_id,
                              method=method, args=jsonable(list(args)), kwargs=jsonable(kwargs))
        return invoke
