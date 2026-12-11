"""Скан рынка для скринера терминала: топ USDT-перпов Bybit по обороту → метрики волатильности
(все монеты топа, у волатильных volatile=True — фильтр на клиенте).

Приоритет — боты (их исполнение и скорость), скринер уступает во всём:
- скан общий на всех и идёт только пока кто-то смотрит скринер (запускается запросом);
- запрос не ждёт скана: отдаём прошлый результат, свежий считается в фоне (ждёт только самый первый запрос);
- свой пул из 2 потоков — скан не занимает общий пул api, через который идут ручные ордера терминала;
- Bybit ответил ограничением частоты или ошибками на большей части монет — скринер молчит BACKOFF_SEC,
  чтобы не съедать лимит публичного API с IP сервера, который нужен ботам."""
import asyncio
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional

from app.domain.screener import analyze
from app.services.bybit import bybit_client

logger = logging.getLogger(__name__)

TOP_N = 50
SCAN_TTL_SEC = 60
CONCURRENCY = 2
PAUSE_SEC = 0.15  # публичный API Bybit режет частые запросы с одного IP
BACKOFF_SEC = 300
RATE_LIMIT_CODES = {10006, 10018}  # Bybit: слишком много запросов / IP ограничен

_pool = ThreadPoolExecutor(max_workers=CONCURRENCY, thread_name_prefix="screener")
_cache: Dict = {"at": 0.0, "data": None}
_state: Dict = {"task": None, "pause_until": 0.0}
_lock = asyncio.Lock()


class RateLimited(Exception):
    pass


def _call(fn, **kw) -> Optional[Dict]:
    try:
        r = fn(**kw)
    except Exception as e:
        if any(str(c) in str(e) for c in RATE_LIMIT_CODES) or "403" in str(e):
            raise RateLimited(str(e)) from e
        logger.warning("[screener] %s: %s", kw.get("symbol", "tickers"), e)
        return None
    if r.get("retCode") in RATE_LIMIT_CODES:
        raise RateLimited(str(r.get("retMsg")))
    return r if r.get("retCode") == 0 else None


async def _bybit(fn, **kw):
    return await asyncio.get_running_loop().run_in_executor(_pool, lambda: _call(fn, **kw))


def hour_turnover(rows_asc: List[list], now_ms: int) -> Optional[float]:
    """Оборот (USDT) последнего закрытого часа по минуткам: сумма [6] за [начало прошлого часа, начало текущего)."""
    cur = now_ms // 3_600_000 * 3_600_000
    prev = cur - 3_600_000
    mins = [r for r in rows_asc if prev <= int(r[0]) < cur]
    return sum(float(r[6]) for r in mins) if len(mins) >= 55 else None  # час без пропусков — иначе не судим


async def _scan_symbol(ticker: Dict, sem: asyncio.Semaphore) -> Optional[Dict]:
    sym = ticker["symbol"]
    async with sem:
        if time.time() < _state["pause_until"]:  # Bybit уже ограничил — остальные монеты не запрашиваем
            return None
        # один запрос на монету: 130 минуток покрывают прошлый час целиком и последние 20 минут
        try:
            k1 = await _bybit(bybit_client.http_client.get_kline, category="linear", symbol=sym, interval="1", limit=130)
        except RateLimited:
            _state["pause_until"] = time.time() + BACKOFF_SEC
            raise
        await asyncio.sleep(PAUSE_SEC)
    if not k1:
        return None
    rows = list(reversed(k1["result"]["list"]))  # Bybit отдаёт от новой к старой; [6] — оборот в USDT
    candles = [{"high": float(r[2]), "low": float(r[3]), "close": float(r[4])} for r in rows]
    return analyze(ticker, candles, hour_turnover(rows, int(time.time() * 1000)), min_avg_candle_pct=0)


async def _scan_now() -> Dict:
    resp = await _bybit(bybit_client.http_client.get_tickers, category="linear")
    if not resp:
        raise RuntimeError("Bybit не отдал тикеры")
    tickers = [t for t in resp["result"]["list"] if t["symbol"].endswith("USDT")]
    tickers.sort(key=lambda t: float(t.get("turnover24h") or 0), reverse=True)
    sem = asyncio.Semaphore(CONCURRENCY)
    top = tickers[:TOP_N]
    got = await asyncio.gather(*[_scan_symbol(t, sem) for t in top], return_exceptions=True)
    if any(isinstance(r, RateLimited) for r in got):
        raise RateLimited("свечи")
    rows = [r for r in got if isinstance(r, dict)]
    if len(rows) < len(top) // 2:  # больше половины монет без данных — Bybit сбоит, прошлый результат лучше
        raise RuntimeError(f"данные только по {len(rows)} из {len(top)} монет")
    rows.sort(key=lambda r: r["avg_candle_pct"], reverse=True)
    return {"scanned_at_ms": int(time.time() * 1000), "rows": rows, "universe": min(TOP_N, len(tickers))}


async def _refresh() -> None:
    try:
        data = await _scan_now()
        _cache.update(at=time.time(), data=data)
    except RateLimited as e:
        _state["pause_until"] = time.time() + BACKOFF_SEC
        logger.warning("[screener] Bybit ограничил частоту — пауза %s с: %s", BACKOFF_SEC, e)
    except Exception as e:
        _state["pause_until"] = time.time() + SCAN_TTL_SEC
        logger.warning("[screener] скан не удался: %s", e)


def _start_refresh() -> asyncio.Task:
    t = _state["task"]
    if t is None or t.done():
        t = _state["task"] = asyncio.create_task(_refresh())
    return t


async def scan() -> Dict:
    """Прошлый результат сразу; если он старше SCAN_TTL_SEC — свежий скан в фоне (один на всех)."""
    async with _lock:
        now = time.time()
        fresh = _cache["data"] and now - _cache["at"] < SCAN_TTL_SEC
        paused = now < _state["pause_until"]
        if not fresh and not paused:
            task = _start_refresh()
        else:
            task = None
    if _cache["data"]:
        return {**_cache["data"], "stale": not fresh, "refreshing": bool(task and not task.done())}
    if task:  # данных ещё нет совсем — первый запрос ждёт скан
        await asyncio.shield(task)
    if _cache["data"]:
        return {**_cache["data"], "stale": False, "refreshing": False}
    return {"scanned_at_ms": None, "rows": [], "error": "Bybit недоступен, скринер повторит позже"}
