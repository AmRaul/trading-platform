"""
График ботов по одной монете: свечи Bybit, индикаторы и сигналы каждого бота (его параметры, его код
сигнала — app/domain/signals/chart_series.py) и что боты реально сделали (ордера, выходы, открытая позиция).

Только чтение; свечи грузятся в момент открытия графика.
"""
import asyncio
import time
from typing import Dict, List, Optional

from app.domain.signals.chart_series import INTERVAL_MS, build_overlay
from app.ports.market_data import MarketData

WARMUP_BARS = 1000      # как у живого сигнала: окно 1000 свечей до первого показанного бара
# Старший ТФ (тренд или дневки Donchian) — всегда с запасом 1000 свечей, как у живого сигнала.
# Одна глубина на все боты графика: иначе кэш по ТФ отдал бы короткий ряд боту, которому нужен длинный.
HIGHER_WARMUP = 1000
MAX_BARS = 6000         # показанное окно; больше — режем начало (≤ 7 страниц Bybit на сигнальный ТФ)


def _sec(ms: int) -> int:
    return ms // 1000


def _bar(c: Dict) -> Dict:
    return {"time": _sec(c["timestamp"]), "open": c["open"], "high": c["high"], "low": c["low"],
            "close": c["close"], "volume": c["volume"]}


def _overlay_key(bot: Dict) -> Optional[tuple]:
    sig = bot.get("entry_signal")
    if not sig:
        return None
    return bot["side"], tuple(sorted((k, str(v)) for k, v in sig.items()))


async def build_chart(market: MarketData, symbol: str, timeframe: str, from_ms: int, to_ms: int,
                      bots: List[Dict], now_ms: Optional[int] = None) -> Dict:
    """bots: [{id, name, exchange, side, entry_signal: dict|None}]. Индикаторы считаются для ботов,
    у которых сигнальный ТФ совпадает с ТФ графика; одинаковые сигналы (сторона + параметры) — один раз."""
    now_ms = now_ms or int(time.time() * 1000)
    iv = INTERVAL_MS[timeframe]
    from_ms = max(from_ms, to_ms - MAX_BARS * iv)
    need_ind = [b for b in bots if b.get("entry_signal") and b["entry_signal"].get("timeframe", "15") == timeframe]
    start = from_ms - (WARMUP_BARS * iv if need_ind else 0)
    candles = await market.get_klines_range(symbol, timeframe, start, to_ms)

    trend_cache: Dict[str, List[Dict]] = {}

    async def series(tf: str) -> List[Dict]:
        if tf not in trend_cache:
            t_iv = INTERVAL_MS[tf]
            trend_cache[tf] = await market.get_klines_range(symbol, tf, start - HIGHER_WARMUP * t_iv, to_ms)
        return trend_cache[tf]

    overlays: Dict[tuple, Dict] = {}
    out_bots = []
    for b in bots:
        info = {k: b[k] for k in ("id", "name", "exchange", "side")}
        info["signal"] = b.get("entry_signal")
        key = _overlay_key(b)
        if b in need_ind and candles:
            if key not in overlays:
                cfg = b["entry_signal"]
                trend = daily = None
                if cfg.get("type") == "donchian":
                    daily = await series("D")
                elif cfg.get("trend_ema_period"):
                    trend = await series(cfg.get("trend_timeframe", "D"))
                ov = await asyncio.to_thread(build_overlay, b["side"], cfg, candles, trend, daily, now_ms)
                overlays[key] = {
                    "lines": [dict(l, points=[{"time": _sec(p["time"]), "value": p["value"]}
                                              for p in l["points"] if p["time"] >= from_ms]) for l in ov["lines"]],
                    "signals": [dict(s, time=_sec(s["time"])) for s in ov["signals"] if s["time"] >= from_ms],
                }
            info["overlay"] = overlays[key]
            info["overlay_note"] = None
        elif b.get("entry_signal"):
            info["overlay"] = None
            info["overlay_note"] = f"индикаторы бота — на ТФ {b['entry_signal'].get('timeframe', '15')}"
        else:
            info["overlay"] = None
            info["overlay_note"] = "бот без сигнала входа — только ордера"
        out_bots.append(info)

    return {
        "symbol": symbol, "timeframe": timeframe, "from": _sec(from_ms), "to": _sec(to_ms),
        "candles": [_bar(c) for c in candles if c["timestamp"] >= from_ms],
        "bots": out_bots,
    }


def default_timeframe(bots: List[Dict]) -> str:
    for b in bots:
        if b.get("entry_signal"):
            return b["entry_signal"].get("timeframe", "15")
    return "5"
