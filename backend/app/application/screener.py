"""Скан рынка для скринера терминала: топ USDT-перпов Bybit по обороту → метрики волатильности
(все монеты топа, у волатильных volatile=True — фильтр на клиенте).
Результат держится в памяти SCAN_TTL_SEC: открытые терминалы не умножают запросы к Bybit."""
import asyncio
import logging
import time
from typing import Dict, List, Optional

from app.domain.screener import analyze
from app.services.bybit import bybit_client

logger = logging.getLogger(__name__)

TOP_N = 50
SCAN_TTL_SEC = 60
CONCURRENCY = 3
PAUSE_SEC = 0.15  # публичный API Bybit режет частые запросы с одного IP

_cache: Dict = {"at": 0.0, "data": None}
_lock = asyncio.Lock()


def _call(fn, **kw) -> Optional[Dict]:
    try:
        r = fn(**kw)
        return r if r.get("retCode") == 0 else None
    except Exception as e:
        logger.warning("[screener] %s: %s", kw.get("symbol", "tickers"), e)
        return None


async def _bybit(fn, **kw):
    return await asyncio.get_running_loop().run_in_executor(None, lambda: _call(fn, **kw))


def hour_turnover(rows_asc: List[list], now_ms: int) -> Optional[float]:
    """Оборот (USDT) последнего закрытого часа по минуткам: сумма [6] за [начало прошлого часа, начало текущего)."""
    cur = now_ms // 3_600_000 * 3_600_000
    prev = cur - 3_600_000
    mins = [r for r in rows_asc if prev <= int(r[0]) < cur]
    return sum(float(r[6]) for r in mins) if len(mins) >= 55 else None  # час без пропусков — иначе не судим


async def _scan_symbol(ticker: Dict, sem: asyncio.Semaphore) -> Optional[Dict]:
    sym = ticker["symbol"]
    async with sem:
        # один запрос на монету: 130 минуток покрывают прошлый час целиком и последние 20 минут
        k1 = await _bybit(bybit_client.http_client.get_kline, category="linear", symbol=sym, interval="1", limit=130)
        await asyncio.sleep(PAUSE_SEC)
    if not k1:
        return None
    rows = list(reversed(k1["result"]["list"]))  # Bybit отдаёт от новой к старой; [6] — оборот в USDT
    candles = [{"high": float(r[2]), "low": float(r[3]), "close": float(r[4])} for r in rows]
    return analyze(ticker, candles, hour_turnover(rows, int(time.time() * 1000)), min_avg_candle_pct=0)


async def scan(force: bool = False) -> Dict:
    async with _lock:
        if not force and _cache["data"] and time.time() - _cache["at"] < SCAN_TTL_SEC:
            return _cache["data"]
        resp = await _bybit(bybit_client.http_client.get_tickers, category="linear")
        if not resp:
            if _cache["data"]:
                return {**_cache["data"], "stale": True}
            return {"scanned_at_ms": None, "rows": [], "error": "Bybit не отдал тикеры"}
        tickers = [t for t in resp["result"]["list"] if t["symbol"].endswith("USDT")]
        tickers.sort(key=lambda t: float(t.get("turnover24h") or 0), reverse=True)
        sem = asyncio.Semaphore(CONCURRENCY)
        rows = [r for r in await asyncio.gather(*[_scan_symbol(t, sem) for t in tickers[:TOP_N]]) if r]
        rows.sort(key=lambda r: r["avg_candle_pct"], reverse=True)
        _cache.update(at=time.time(), data={"scanned_at_ms": int(time.time() * 1000), "rows": rows,
                                            "universe": min(TOP_N, len(tickers))})
        return _cache["data"]
