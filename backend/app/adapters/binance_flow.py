"""Объём покупок и продаж по рынку (тейкеры) из свечей фьючерсов Binance — для CVD терминала.

У Bybit в свечах только общий объём, кто агрессор — не видно; Binance отдаёт объём покупок тейкеров
в каждой свече (поле 9) за всю историю. Binance — крупнейший объём по перпам, его CVD — общепринятый ориентир.

Свечи в формате candle_cache (timestamp, open, high, low, close, volume), но с другим смыслом полей:
open — покупки тейкеров, high — продажи тейкеров (в монетах), volume — весь объём. low/close не нужны.
"""
import logging
from typing import Dict, List

import httpx

logger = logging.getLogger(__name__)

URL = "https://fapi.binance.com/fapi/v1/klines"
INTERVAL = {"1": "1m", "3": "3m", "5": "5m", "15": "15m", "30": "30m",
            "60": "1h", "120": "2h", "240": "4h", "D": "1d"}
LIMIT = 1500


async def taker_klines(symbol: str, timeframe: str, start_ms: int, end_ms: int, client=None) -> List[Dict]:
    """Свечи [start, end] по возрастанию: open = покупки, high = продажи тейкеров. Нет монеты — пусто."""
    tf = INTERVAL.get(timeframe)
    if not tf:
        return []
    own = client is None
    client = client or httpx.AsyncClient(timeout=10)
    out: Dict[int, Dict] = {}
    since = start_ms
    try:
        for _ in range(10):   # 3000 баров + прогрев — 3 запроса
            r = await client.get(URL, params={"symbol": symbol, "interval": tf, "startTime": since,
                                              "endTime": end_ms, "limit": LIMIT})
            if r.status_code != 200:   # 400 — такой монеты на Binance нет
                if r.status_code != 400:
                    logger.warning("[Binance] свечи %s %s: %s %s", symbol, tf, r.status_code, r.text[:200])
                break
            rows = r.json()
            for k in rows:
                t, vol, buy = int(k[0]), float(k[5]), float(k[9])
                out[t] = {"timestamp": t, "open": buy, "high": vol - buy, "low": 0.0, "close": 0.0, "volume": vol}
            if len(rows) < LIMIT:
                break
            since = int(rows[-1][0]) + 1
    except Exception as e:
        logger.warning("[Binance] свечи %s %s: %s", symbol, tf, e)
    finally:
        if own:
            await client.aclose()
    return [out[t] for t in sorted(out)]


def cvd(rows: List[Dict]) -> List[Dict]:
    """Накопленная дельта (покупки − продажи) от первой свечи: [{time(ms), value}]."""
    acc, pts = 0.0, []
    for r in rows:
        acc += r["open"] - r["high"]
        pts.append({"time": r["timestamp"], "value": acc})
    return pts
