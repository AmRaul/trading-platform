"""Крупные сделки Bybit на графике терминала.

Истории сделок у Bybit нет (REST отдаёт последние 1000 — у BTC это секунды), поэтому пишем сами:
монету, которую открыли в терминале с «Крупными», слушаем WATCH_SEC в публичном потоке publicTrade.
Исполнения одной рыночной заявки приходят пачкой с одним временем и стороной — склеиваем их в одну сделку.
Крупная — от порога монеты: доля SHARE среднего минутного оборота за сутки, но не меньше MIN_USD.
Хранение — Redis, по монете sorted set по времени, KEEP_MS.

Только процесс api (не trader): боты этим не пользуются.
"""
import asyncio
import json
import logging
import time
from typing import Dict, List, Optional

import httpx

logger = logging.getLogger(__name__)

WS_URL = "wss://stream.bybit.com/v5/public/linear"
TICKER_URL = "https://api.bybit.com/v5/market/tickers"
WATCH_SEC = 24 * 3600
MAX_SYMBOLS = 30
KEEP_MS = 7 * 86_400_000
MIN_USD = 20_000
SHARE = 0.1                  # заявка на десятую часть средней минуты оборота
THRESHOLD_TTL = 3600
PER_BAR_SIDE = 3             # на свечу и сторону — не больше трёх самых крупных


def _key(symbol: str) -> str:
    return f"bigtrades:{symbol}"


def group(trades: List[dict]) -> List[dict]:
    """Исполнения потока → заявки: одно время T и сторона S — одна рыночная заявка.
    Возвращает [{t, p (средняя цена), u ($), b (покупка)}]."""
    acc: Dict[tuple, list] = {}
    for x in trades:
        k = (int(x["T"]), x["S"])
        q, p = float(x["v"]), float(x["p"])
        a = acc.setdefault(k, [0.0, 0.0])
        a[0] += q
        a[1] += q * p
    return [{"t": t, "p": u / q, "u": u, "b": s == "Buy"} for (t, s), (q, u) in acc.items() if q > 0]


def top_per_bar(trades: List[dict], iv_ms: int, n: int = PER_BAR_SIDE) -> List[dict]:
    """Не засорять график: на свечу и сторону — n самых крупных."""
    buckets: Dict[tuple, List[dict]] = {}
    for x in trades:
        buckets.setdefault((x["t"] // iv_ms, x["b"]), []).append(x)
    out = []
    for xs in buckets.values():
        out += sorted(xs, key=lambda x: -x["u"])[:n]
    return sorted(out, key=lambda x: x["t"])


class BigTrades:
    def __init__(self):
        self.watch: Dict[str, float] = {}          # монета → до какого времени слушать
        self.threshold: Dict[str, tuple] = {}      # монета → (порог $, когда посчитан)
        self.subscribed: set = set()
        self._task: Optional[asyncio.Task] = None
        self._dirty = False

    # --- кто смотрит ---
    def touch(self, symbol: str) -> None:
        """Монету открыли с «Крупными» — слушать ещё WATCH_SEC."""
        now = time.time()
        if symbol not in self.watch:
            self._dirty = True
        self.watch[symbol] = now + WATCH_SEC
        for s, until in list(self.watch.items()):
            if until < now:
                self.watch.pop(s, None)
        if len(self.watch) > MAX_SYMBOLS:          # самые давние — вон
            for s in sorted(self.watch, key=self.watch.get)[:len(self.watch) - MAX_SYMBOLS]:
                self.watch.pop(s, None)
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None

    # --- чтение ---
    async def read(self, symbol: str, start_ms: int, end_ms: int) -> List[dict]:
        from app.core.redis import get_redis
        try:
            raw = await (await get_redis()).zrangebyscore(_key(symbol), start_ms, end_ms)
        except Exception as e:
            logger.warning("big trades read %s: %s", symbol, e)
            return []
        return [json.loads(r) for r in raw]

    # --- порог ---
    async def _threshold(self, symbol: str) -> float:
        got = self.threshold.get(symbol)
        if got and time.time() - got[1] < THRESHOLD_TTL:
            return got[0]
        thr = got[0] if got else MIN_USD
        try:
            async with httpx.AsyncClient(timeout=10) as c:
                r = await c.get(TICKER_URL, params={"category": "linear", "symbol": symbol})
                lst = r.json().get("result", {}).get("list") or []
                if lst:
                    thr = max(MIN_USD, float(lst[0]["turnover24h"]) / 1440 * SHARE)
        except Exception as e:
            logger.warning("big trades threshold %s: %s", symbol, e)
        self.threshold[symbol] = (thr, time.time())
        return thr

    # --- поток ---
    async def _sync_subs(self, ws) -> None:
        want = {s for s, until in self.watch.items() if until > time.time()}
        add, drop = sorted(want - self.subscribed), sorted(self.subscribed - want)
        for op, syms in (("subscribe", add), ("unsubscribe", drop)):
            for i in range(0, len(syms), 10):
                await ws.send(json.dumps({"op": op, "args": [f"publicTrade.{s}" for s in syms[i:i + 10]]}))
        self.subscribed = (self.subscribed | set(add)) - set(drop)

    async def _store(self, symbol: str, trades: List[dict]) -> None:
        thr = await self._threshold(symbol)
        big = [x for x in group(trades) if x["u"] >= thr]
        if not big:
            return
        from app.core.redis import get_redis
        r = await get_redis()
        key = _key(symbol)
        await r.zadd(key, {json.dumps({**x, "u": round(x["u"])}, separators=(",", ":")): x["t"] for x in big})
        await r.zremrangebyscore(key, 0, int(time.time() * 1000) - KEEP_MS)
        await r.expire(key, KEEP_MS // 1000 + 86_400)

    async def _run(self) -> None:
        import websockets
        while any(until > time.time() for until in self.watch.values()):
            try:
                async with websockets.connect(WS_URL, ping_interval=None, open_timeout=10) as ws:
                    self.subscribed = set()
                    await self._sync_subs(ws)
                    last_ping = time.monotonic()
                    while self.subscribed or any(until > time.time() for until in self.watch.values()):
                        try:
                            msg = await asyncio.wait_for(ws.recv(), timeout=5)
                        except asyncio.TimeoutError:
                            msg = None
                        if time.monotonic() - last_ping > 20:
                            await ws.send('{"op":"ping"}')
                            last_ping = time.monotonic()
                            self._dirty = True        # заодно отписка от тех, кого перестали смотреть
                        if self._dirty:
                            self._dirty = False
                            await self._sync_subs(ws)
                        if not msg:
                            continue
                        d = json.loads(msg)
                        topic = d.get("topic", "")
                        if topic.startswith("publicTrade.") and d.get("data"):
                            await self._store(topic.split(".", 1)[1], d["data"])
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.warning("big trades stream: %s", e)
                await asyncio.sleep(5)
        self.subscribed = set()


big_trades = BigTrades()
