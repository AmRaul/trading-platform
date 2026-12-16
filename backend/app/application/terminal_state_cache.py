"""Кэш состояния счёта для /state (баланс, позиции, ордера): TTL_SEC на счёт.

Счёт открыт на телефоне и на сайте, в двух вкладках — к бирже уходит один запрос, а не по запросу
на каждый экран; одновременные запросы ждут один и тот же ответ.

Терминал изменил счёт (ордер, отмена, стопы, закрытие) — drop(): следующий /state идёт на биржу.
Ответ, запрошенный до изменения и пришедший после, в кэш не ложится (поколение счёта сменилось)."""
import asyncio
import time
from typing import Any, Awaitable, Callable, Dict, Hashable, Tuple

TTL_SEC = 1.5

_gen: Dict[Hashable, int] = {}
_entries: Dict[Hashable, Tuple[int, float, Any]] = {}
_inflight: Dict[Hashable, Tuple[int, "asyncio.Future"]] = {}


async def get(key: Hashable, fetch: Callable[[], Awaitable[Any]]) -> Any:
    gen = _gen.get(key, 0)
    hit = _entries.get(key)
    if hit and hit[0] == gen and time.monotonic() - hit[1] < TTL_SEC:
        return hit[2]
    flying = _inflight.get(key)
    if flying and flying[0] == gen:
        # shield: закрыл вкладку один — запрос к бирже для остальных не отменяется
        return await asyncio.shield(flying[1])
    task = asyncio.ensure_future(fetch())
    _inflight[key] = (gen, task)
    try:
        result = await asyncio.shield(task)
    finally:
        if _inflight.get(key, (None, None))[1] is task:
            del _inflight[key]
    if _gen.get(key, 0) == gen:
        _entries[key] = (gen, time.monotonic(), result)
    return result


def drop(key: Hashable) -> None:
    _gen[key] = _gen.get(key, 0) + 1
    _entries.pop(key, None)


def reset() -> None:
    _gen.clear()
    _entries.clear()
    _inflight.clear()
