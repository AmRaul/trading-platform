"""Общий кэш свечей графиков: закрытые — из Redis, с биржи только хвост."""
import asyncio
import sys

import pytest

from app.application import candle_cache as cc

IV = 900_000                    # 15m
NOW = 1_000 * IV + 300_000      # внутри открытой свечи 1000


def bars(a, b):
    return [{"timestamp": t * IV, "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5, "volume": float(t)}
            for t in range(a, b + 1)]


class Exchange:
    def __init__(self, first=0):
        self.calls, self.first = [], first

    async def fetch(self, s, e):
        self.calls.append((s, e))
        await asyncio.sleep(0.01)
        return [c for c in bars(self.first, NOW // IV) if s <= c["timestamp"] <= e]


class MemRedis:
    def __init__(self):
        self.d = {}

    async def get(self, k):
        return self.d.get(k)

    async def set(self, k, v, ex=None):
        self.d[k] = v


@pytest.fixture(autouse=True)
def redis(monkeypatch):
    r = MemRedis()

    async def get():
        return r
    monkeypatch.setattr(sys.modules["app.core.redis"], "get_redis", get)
    cc.reset()
    yield r
    cc.reset()


async def test_second_open_fetches_only_the_tail():
    ex = Exchange()
    first = await cc.get_range("bybit", "BTCUSDT", "15", 500 * IV, NOW, ex.fetch, now_ms=NOW)
    assert len(first) == 501 and ex.calls == [(500 * IV, NOW)]
    cc.reset()                                   # другой процесс / после памяти — только Redis
    again = await cc.get_range("bybit", "BTCUSDT", "15", 600 * IV, NOW, ex.fetch, now_ms=NOW)
    assert ex.calls[1] == (1000 * IV, NOW)       # хвост: открытая свеча, закрытые — из Redis
    assert [c["timestamp"] for c in again] == [t * IV for t in range(600, 1001)]


async def test_open_candle_never_stored():
    ex = Exchange()
    await cc.get_range("bybit", "BTCUSDT", "15", 900 * IV, NOW, ex.fetch, now_ms=NOW)
    cc.reset()
    stored = await cc._load(cc._key("bybit", "BTCUSDT", "15"))
    assert stored["rows"][-1][0] == 999 * IV     # 1000-я ещё открыта


async def test_concurrent_opens_share_one_fetch():
    ex = Exchange()
    res = await asyncio.gather(*(cc.get_range("bybit", "ETHUSDT", "15", 900 * IV, NOW, ex.fetch, now_ms=NOW)
                                 for _ in range(50)))
    assert len(ex.calls) == 1 and all(len(r) == 101 for r in res)


async def test_longer_window_than_cached_refetches():
    ex = Exchange()
    await cc.get_range("bybit", "SOLUSDT", "15", 900 * IV, NOW, ex.fetch, now_ms=NOW)
    cc.reset()
    longer = await cc.get_range("bybit", "SOLUSDT", "15", 100 * IV, NOW, ex.fetch, now_ms=NOW)
    assert ex.calls[-1] == (100 * IV, NOW) and len(longer) == 901


async def test_young_coin_not_refetched_before_listing():
    ex = Exchange(first=950)                     # листинг позже начала окна
    await cc.get_range("bybit", "NEWUSDT", "15", 0, NOW, ex.fetch, now_ms=NOW)
    cc.reset()
    await cc.get_range("bybit", "NEWUSDT", "15", 0, NOW, ex.fetch, now_ms=NOW)
    assert ex.calls[1] == (1000 * IV, NOW)


async def test_unknown_coin_not_cached_and_old_window_bypasses():
    async def empty(s, e):
        return []
    assert await cc.get_range("bybit", "NOPEUSDT", "15", 0, NOW, empty, now_ms=NOW) == []
    assert await cc._load(cc._key("bybit", "NOPEUSDT", "15")) is None
    ex = Exchange()
    await cc.get_range("bybit", "BTCUSDT", "15", 100 * IV, 200 * IV, ex.fetch, now_ms=NOW)
    assert ex.calls == [(100 * IV, 200 * IV)]   # история далеко в прошлом — мимо кэша
