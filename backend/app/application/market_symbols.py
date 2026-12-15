"""Список монет терминала: все USDT-перпы биржи + цена, изменение за 24 ч, оборот.

Монеты меняются редко (листинги/делистинги) — список держим INSTRUMENTS_TTL_SEC; цены — TICKERS_TTL_SEC.
Публичный REST биржи асинхронно (httpx), без потоков: ботам не мешает (см. приоритет ботов).
Запросы — только когда кто-то открыл список монет в терминале; кэш общий на всех пользователей.
Биржа не ответила — отдаём прошлый список (stale), а не ошибку."""
import asyncio
import logging
import time
from typing import Dict, List, Optional

import httpx

logger = logging.getLogger(__name__)

INSTRUMENTS_TTL_SEC = 6 * 3600
TICKERS_TTL_SEC = 30
HTTP_TIMEOUT_SEC = 10
EXCHANGES = ("bybit", "bitget")

BYBIT = "https://api.bybit.com"
BITGET = "https://api.bitget.com"

_cache: Dict[str, Dict] = {ex: {"instruments": None, "inst_at": 0.0, "tickers": None, "tick_at": 0.0,
                                "inst_fail_at": 0.0} for ex in EXCHANGES}
LISTED_RETRY_SEC = 60
_locks: Dict[str, asyncio.Lock] = {ex: asyncio.Lock() for ex in EXCHANGES}


def _f(v) -> Optional[float]:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


# ---------- разбор ответов бирж (чистые функции — под тесты) ----------

def parse_bybit_instruments(items: List[Dict]) -> Dict[str, str]:
    """symbol → base: только бессрочные USDT-контракты в торговле (без USDC и срочных фьючерсов)."""
    return {i["symbol"]: i["baseCoin"] for i in items
            if i.get("quoteCoin") == "USDT" and i.get("contractType") == "LinearPerpetual" and i.get("status") == "Trading"}


def parse_bybit_tickers(items: List[Dict]) -> Dict[str, Dict]:
    out = {}
    for t in items:
        pct = _f(t.get("price24hPcnt"))
        out[t["symbol"]] = {"last_price": _f(t.get("lastPrice")),
                            "change_24h_pct": None if pct is None else round(pct * 100, 2),
                            "turnover_24h": _f(t.get("turnover24h"))}
    return out


def parse_bitget_instruments(items: List[Dict]) -> Dict[str, str]:
    return {i["symbol"]: i["baseCoin"] for i in items
            if i.get("quoteCoin") == "USDT" and i.get("symbolType") == "perpetual" and i.get("symbolStatus") == "normal"}


def parse_bitget_tickers(items: List[Dict]) -> Dict[str, Dict]:
    out = {}
    for t in items:
        pct = _f(t.get("change24h"))
        out[t["symbol"]] = {"last_price": _f(t.get("lastPr")),
                            "change_24h_pct": None if pct is None else round(pct * 100, 2),
                            "turnover_24h": _f(t.get("usdtVolume") or t.get("quoteVolume"))}
    return out


def merge(instruments: Dict[str, str], tickers: Dict[str, Dict]) -> List[Dict]:
    """Монеты биржи с ценами; сортировка по обороту (самые ликвидные сверху)."""
    empty = {"last_price": None, "change_24h_pct": None, "turnover_24h": None}
    rows = [{"symbol": s, "base": b, **tickers.get(s, empty)} for s, b in instruments.items()]
    rows.sort(key=lambda r: r["turnover_24h"] or 0, reverse=True)
    return rows


# ---------- запросы к биржам ----------

async def _get(c: httpx.AsyncClient, url: str, params: Dict) -> Dict:
    r = await c.get(url, params=params)
    r.raise_for_status()
    return r.json()


async def _bybit_instruments(c: httpx.AsyncClient) -> Dict[str, str]:
    items, cursor = [], None
    for _ in range(5):  # ~1000 контрактов на страницу, хватает с запасом
        params = {"category": "linear", "limit": 1000, **({"cursor": cursor} if cursor else {})}
        res = (await _get(c, f"{BYBIT}/v5/market/instruments-info", params))["result"]
        items += res.get("list") or []
        cursor = res.get("nextPageCursor")
        if not cursor:
            break
    return parse_bybit_instruments(items)


async def _bybit_tickers(c: httpx.AsyncClient) -> Dict[str, Dict]:
    return parse_bybit_tickers((await _get(c, f"{BYBIT}/v5/market/tickers", {"category": "linear"}))["result"]["list"])


async def _bitget_instruments(c: httpx.AsyncClient) -> Dict[str, str]:
    return parse_bitget_instruments(
        (await _get(c, f"{BITGET}/api/v2/mix/market/contracts", {"productType": "USDT-FUTURES"}))["data"] or [])


async def _bitget_tickers(c: httpx.AsyncClient) -> Dict[str, Dict]:
    return parse_bitget_tickers(
        (await _get(c, f"{BITGET}/api/v2/mix/market/tickers", {"productType": "USDT-FUTURES"}))["data"] or [])


FETCH = {
    "bybit": (_bybit_instruments, _bybit_tickers),
    "bitget": (_bitget_instruments, _bitget_tickers),
}


async def symbols(exchange: str) -> Dict:
    """{exchange, symbols: [{symbol, base, last_price, change_24h_pct, turnover_24h}], stale}."""
    if exchange not in EXCHANGES:
        raise ValueError(exchange)
    c = _cache[exchange]
    stale = False
    async with _locks[exchange]:
        now = time.time()
        need_inst = c["instruments"] is None or now - c["inst_at"] > INSTRUMENTS_TTL_SEC
        need_tick = c["tickers"] is None or now - c["tick_at"] > TICKERS_TTL_SEC
        if need_inst or need_tick:
            fetch_inst, fetch_tick = FETCH[exchange]
            try:
                async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_SEC) as client:
                    if need_inst:
                        c["instruments"], c["inst_at"] = await fetch_inst(client), time.time()
                    if need_tick:
                        c["tickers"], c["tick_at"] = await fetch_tick(client), time.time()
            except Exception as e:
                logger.warning("[symbols] %s: %s", exchange, e)
                stale = True
                if need_tick:  # не долбить биржу на каждый запрос — следующая попытка через TTL цен
                    c["tick_at"] = time.time()
    if c["instruments"] is None:
        return {"exchange": exchange, "symbols": [], "stale": True, "error": "биржа не отдала список монет"}
    return {"exchange": exchange, "symbols": merge(c["instruments"], c["tickers"] or {}), "stale": stale}


async def listed(exchange: str) -> Optional[set]:
    """Монеты биржи в торговле (без цен) — проверить, что символ настоящий.
    None — список узнать не удалось (биржа не ответила); повтор не чаще LISTED_RETRY_SEC."""
    c = _cache[exchange]
    async with _locks[exchange]:
        now = time.time()
        stale = c["instruments"] is None or now - c["inst_at"] > INSTRUMENTS_TTL_SEC
        if stale and now - c["inst_fail_at"] > LISTED_RETRY_SEC:
            try:
                async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_SEC) as client:
                    c["instruments"], c["inst_at"] = await FETCH[exchange][0](client), time.time()
            except Exception as e:
                logger.warning("[symbols] %s: %s", exchange, e)
                c["inst_fail_at"] = now
    return set(c["instruments"]) if c["instruments"] is not None else None
