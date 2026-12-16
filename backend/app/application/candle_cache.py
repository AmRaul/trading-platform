"""Общий кэш свечей графиков (терминал, график ботов) в Redis.

Все IP-лимиты биржи — на сервер (Bybit: 600 запросов / 5 с), а графики смотрят одни и те же монеты.
Закрытые свечи не меняются — храним их по (биржа, монета, ТФ) и догружаем с биржи только хвост
после последней закрытой. 100 человек на графике BTC 15m — один запрос хвоста, а не 100 по 5 страниц.

Ключ Redis candles:<source>:<symbol>:<tf> = {"from": ms, "rows": [[t, o, h, l, c, v], ...]}:
закрытые свечи по возрастанию; "from" — начало запрошенного когда-то окна: раньше rows[0] свечей у
биржи нет (молодая монета), повторно не спрашиваем.

Сигналы ботов (trader) сюда не ходят: им нужен ответ биржи без посредников.
"""
import asyncio
import json
import logging
import time
from typing import Awaitable, Callable, Dict, List, Optional, Tuple

from app.domain.signals.chart_series import INTERVAL_MS

logger = logging.getLogger(__name__)

KEEP_BARS = 8000            # график ботов: 6000 показанных + 1000 прогрева, с запасом
KEY_TTL_SEC = 3 * 86_400    # монету давно не смотрели — ключ уходит сам
MEMO_SEC = 2.0              # одновременные открытия графика — один поход за хвостом

Fetch = Callable[[int, int], Awaitable[List[Dict]]]

_memo: Dict[str, Tuple[float, int, List[list]]] = {}     # key → (истекает, from, все свечи вкл. открытую)
_inflight: Dict[str, asyncio.Future] = {}


def _key(source: str, symbol: str, tf: str) -> str:
    return f"candles:{source}:{symbol}:{tf}"


def _row(c: Dict) -> list:
    return [c["timestamp"], c["open"], c["high"], c["low"], c["close"], c["volume"]]


def _dict(r: list) -> Dict:
    return {"timestamp": r[0], "open": r[1], "high": r[2], "low": r[3], "close": r[4], "volume": r[5]}


async def _load(key: str) -> Optional[dict]:
    from app.core.redis import get_redis
    try:
        raw = await (await get_redis()).get(key)
        return json.loads(raw) if raw else None
    except Exception as e:      # кэш недоступен — просто идём на биржу
        logger.warning("candle cache read %s: %s", key, e)
        return None


async def _save(key: str, frm: int, rows: List[list]) -> None:
    from app.core.redis import get_redis
    if len(rows) > KEEP_BARS:
        rows = rows[-KEEP_BARS:]
        frm = rows[0][0]
    try:
        await (await get_redis()).set(key, json.dumps({"from": frm, "rows": rows}, separators=(",", ":")),
                                      ex=KEY_TTL_SEC)
    except Exception as e:
        logger.warning("candle cache write %s: %s", key, e)


async def _refresh(key: str, iv: int, start: int, now: int, fetch: Fetch) -> Tuple[int, List[list]]:
    """Свечи от start до сейчас (последняя может быть открытой): закрытые из Redis + хвост с биржи."""
    stored = await _load(key)
    if stored and stored["from"] <= start:
        frm, closed = stored["from"], stored["rows"]
        tail_from = closed[-1][0] + iv if closed else frm
        tail = [_row(c) for c in await fetch(tail_from, now)] if tail_from <= now else []
        rows = closed + [r for r in tail if not closed or r[0] > closed[-1][0]]
    else:
        frm = start
        rows = [_row(c) for c in await fetch(start, now)]
        if not rows:
            return frm, []          # нет монеты / биржа не ответила — не кэшируем пустоту
    done = [r for r in rows if r[0] + iv <= now]
    if done:
        await _save(key, frm, done)
    return frm, rows


async def get_range(source: str, symbol: str, tf: str, start: int, end: int, fetch: Fetch,
                    now_ms: Optional[int] = None) -> List[Dict]:
    """Свечи с открытием в [start, end] по возрастанию — как get_klines_range адаптера биржи.
    fetch(start, end) — запрос к бирже, только на то, чего нет в кэше."""
    iv = INTERVAL_MS.get(tf)
    now = now_ms or int(time.time() * 1000)
    if iv is None or end < now - 2 * iv:
        return await fetch(start, end)      # старое окно (история графика бота) — редко, без кэша
    key = _key(source, symbol, tf)

    memo = _memo.get(key)
    if memo and memo[0] > time.monotonic() and memo[1] <= start:
        rows = memo[2]
    else:
        fut = _inflight.get(key)
        if fut is None:
            fut = asyncio.ensure_future(_refresh(key, iv, start, now, fetch))
            _inflight[key] = fut
            fut.add_done_callback(lambda _: _inflight.pop(key, None))
            frm, rows = await asyncio.shield(fut)
            _memo[key] = (time.monotonic() + MEMO_SEC, frm, rows)
        else:
            frm, rows = await asyncio.shield(fut)
            if frm > start:                 # чужой запрос был на окно короче — догружаем своё
                frm, rows = await _refresh(key, iv, start, now, fetch)
    return [_dict(r) for r in rows if start <= r[0] <= end]


class CachedBybitCandles:
    """MarketData для графика ботов: get_klines_range через общий кэш, остальное — напрямую."""

    def __init__(self, market):
        self.market = market

    def __getattr__(self, name):
        return getattr(self.market, name)

    async def get_klines_range(self, symbol: str, interval: str, start_ms: int, end_ms: int) -> List[Dict]:
        return await get_range("bybit", symbol, interval, start_ms, end_ms,
                               lambda s, e: self.market.get_klines_range(symbol, interval, s, e))


def reset() -> None:
    _memo.clear()
    _inflight.clear()
