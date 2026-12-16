"""Кэш /state терминала и отдельный пул потоков для бирж."""
import asyncio
import threading

import pytest

from app.application import terminal_state_cache as cache
from app.core import exchange_pool


@pytest.fixture(autouse=True)
def clean():
    cache.reset()
    yield
    cache.reset()


def _counter(result="r", delay=0.0):
    calls = {"n": 0}

    async def fetch():
        calls["n"] += 1
        n = calls["n"]
        await asyncio.sleep(delay)
        return f"{result}{n}"
    return fetch, calls


async def test_second_request_within_ttl_served_from_cache():
    fetch, calls = _counter()
    assert await cache.get(("bybit", 1), fetch) == "r1"
    assert await cache.get(("bybit", 1), fetch) == "r1"
    assert calls["n"] == 1
    assert await cache.get(("bybit", 2), fetch) == "r2"   # другой счёт — свой запрос


async def test_expired_entry_refetched(monkeypatch):
    fetch, calls = _counter()
    await cache.get(("bybit", 1), fetch)
    monkeypatch.setattr(cache, "TTL_SEC", 0)
    assert await cache.get(("bybit", 1), fetch) == "r2"


async def test_concurrent_requests_share_one_exchange_call():
    fetch, calls = _counter(delay=0.05)
    got = await asyncio.gather(*(cache.get(("bitget", 7), fetch) for _ in range(5)))
    assert got == ["r1"] * 5 and calls["n"] == 1


async def test_drop_after_action_forces_fresh_state():
    fetch, calls = _counter()
    await cache.get(("bybit", 1), fetch)
    cache.drop(("bybit", 1))
    assert await cache.get(("bybit", 1), fetch) == "r2"


async def test_response_started_before_action_is_not_cached():
    fetch, calls = _counter(delay=0.05)
    early = asyncio.ensure_future(cache.get(("bybit", 1), fetch))   # опрос ушёл на биржу
    await asyncio.sleep(0.01)
    cache.drop(("bybit", 1))                                         # тем временем поставили ордер
    late = await cache.get(("bybit", 1), fetch)                      # к старому запросу не присоединяется
    assert await early == "r1" and late == "r2"
    assert await cache.get(("bybit", 1), fetch) == "r2"              # в кэше — свежий


async def test_errors_are_not_cached():
    calls = {"n": 0}

    async def fetch():
        calls["n"] += 1
        if calls["n"] == 1:
            raise asyncio.TimeoutError()
        return "ok"
    with pytest.raises(asyncio.TimeoutError):
        await cache.get(("bybit", 1), fetch)
    assert await cache.get(("bybit", 1), fetch) == "ok"


async def test_closed_tab_does_not_cancel_request_for_others():
    fetch, calls = _counter(delay=0.05)
    first = asyncio.ensure_future(cache.get(("bybit", 1), fetch))
    await asyncio.sleep(0.01)
    second = asyncio.ensure_future(cache.get(("bybit", 1), fetch))
    await asyncio.sleep(0)
    first.cancel()
    assert await second == "r1" and calls["n"] == 1


async def test_exchange_calls_run_in_own_pool():
    name = await exchange_pool.run_exchange(lambda: threading.current_thread().name)
    assert name.startswith("exchange")
