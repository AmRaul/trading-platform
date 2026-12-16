"""Отдельный пул потоков для синхронных вызовов бирж (pybit).

Вызов ждёт сеть ~0,3 с и всё это время держит поток. В общем пуле asyncio потоков ≈ ядра + 4:
десяток открытых терминалов (опрос /state) занял бы его целиком, и рыночный ордер из терминала
ждал бы в очереди за чужими опросами. Расчёты индикаторов (to_thread) остаются в общем пуле
и с сетью не конкурируют. В trader свой процесс и свой экземпляр пула."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, TypeVar

T = TypeVar("T")

# Потоки почти всё время спят в ожидании сети — их можно много; верхняя граница — лимит Bybit по IP.
MAX_WORKERS = 64

_pool = ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix="exchange")


async def run_exchange(fn: Callable[[], T]) -> T:
    return await asyncio.get_running_loop().run_in_executor(_pool, fn)
