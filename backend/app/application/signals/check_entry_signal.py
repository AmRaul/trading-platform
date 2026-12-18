import asyncio
import json
import time
from typing import Dict, Optional

from app.ports.market_data import MarketData
from app.domain.signals.entry_signal import (
    EXIT_EVALUATORS, EntrySignalResult, closed_candles, evaluate_entry,
)
from app.domain.trading.basket import percentiles

# 1000 свечей — максимум одного запроса Bybit. Для MRC length=200 этого
# достаточно: на истории BTC 15m risk_zone по окну 1000 совпадает с расчётом
# по полной истории в 100% проверенных точек. Supertrend 15m + EMA50/EMA200 на 4h
# совпадают с исследованием на SOL/AVAX/LINK/ETH/XRP, кроме 1 бара из ~24 000 —
# в точке пересечения EMA50/EMA200 (разница 3e-7), см.
# services/backtester/research/verify_supertrend_live.py.
SIGNAL_CANDLES = 1000
TREND_CANDLES = 1000

INTERVAL_MS = {"1": 60_000, "3": 180_000, "5": 300_000, "15": 900_000, "30": 1_800_000,
               "60": 3_600_000, "120": 7_200_000, "240": 14_400_000, "D": 86_400_000}

NO_DATA = EntrySignalResult(False, reason="биржа не отдала свечи, повтор через минуту", data_missing=True)
DAY_MS = INTERVAL_MS["D"]


class CheckEntrySignalUseCase:
    """Загружает закрытые свечи и проверяет сигнал входа для одного symbol/side/конфига."""

    def __init__(self, market_data: MarketData):
        self.market_data = market_data
        # рейтинг меняется раз в сутки (закрытие дневки): (день, конфиг фильтра) → {монета: перцентиль}
        self._ranks: Dict[tuple, Dict[str, float]] = {}

    async def _percentiles(self, rf: Dict, now_ms: int) -> Optional[Dict[str, float]]:
        """Рейтинг по закрытым дневкам вселенной; None — биржа не отдала свечи какой-то монеты."""
        key = (now_ms // DAY_MS, json.dumps(rf, sort_keys=True))
        if key in self._ranks:
            return self._ranks[key]
        lookback, min_history = rf.get("lookback_days", 28), rf.get("min_history_days", 90)
        limit = min(1000, max(min_history, lookback + 1) + 2)
        raws = await asyncio.gather(*(self.market_data.get_klines(s, "D", limit) for s in rf["universe"]))
        if not all(raws):
            return None
        closes = {s: [c["close"] for c in closed_candles(r, DAY_MS, now_ms)] for s, r in zip(rf["universe"], raws)}
        self._ranks = {key: percentiles(closes, lookback, min_history)}
        return self._ranks[key]

    async def _rank_filter(self, symbol: str, side: str, cfg: Dict, result: EntrySignalResult,
                           now_ms: int) -> EntrySignalResult:
        """Сигнал сработал — пропускаем, только если монета в нужной части рейтинга доходности."""
        rf = cfg.get("rank_filter")
        if not rf or not result.triggered:
            return result
        ranks = await self._percentiles(rf, now_ms)
        if ranks is None:
            return NO_DATA
        p = ranks.get(symbol)
        limit = rf.get("max_percentile", 0.5)
        if p is None:
            result.triggered, result.reason = False, "монеты нет в рейтинге — вход пропущен"
        elif (p > limit) if side == "SHORT" else (p < 1 - limit):
            result.triggered = False
            result.reason = f"рейтинг {p:.2f}: монета {'сильнее' if side == 'SHORT' else 'слабее'} рынка — вход пропущен"
        else:
            result.reason = f"сигнал, рейтинг {p:.2f}"
        return result

    async def _candles(self, symbol: str, cfg: Dict, now_ms: int, tf: Optional[str] = None):
        """None — биржа не отдала один из рядов (адаптер при ошибке возвращает [])."""
        tf = tf or cfg.get("timeframe", "15")
        raw = await self.market_data.get_klines(symbol, tf, SIGNAL_CANDLES)
        if not raw:
            return None
        signal_candles = closed_candles(raw, INTERVAL_MS[tf], now_ms)
        daily = None
        if cfg.get("type") == "donchian":
            # канал Donchian, выход по EMA и фильтр режима — по закрытым дневкам;
            # для EMA200 фильтра — 1000 дневок, чтобы EMA сошлась с расчётом по полной истории
            raw_d = await self.market_data.get_klines(
                symbol, "D", TREND_CANDLES if cfg.get("donchian_trend_filter") else 250)
            if not raw_d:
                return None
            daily = closed_candles(raw_d, INTERVAL_MS["D"], now_ms)
        return signal_candles, daily

    @staticmethod
    def exit_timeframe(cfg: Dict) -> str:
        return cfg.get("exit_timeframe") or cfg.get("timeframe", "15")

    async def execute_exit(self, symbol: str, side: str, cfg: Dict, now_ms: Optional[int] = None) -> EntrySignalResult:
        """Сигнал выхода для открытой позиции (сейчас — только donchian)."""
        now_ms = now_ms or int(time.time() * 1000)
        got = await self._candles(symbol, cfg, now_ms, self.exit_timeframe(cfg))
        if got is None:
            return NO_DATA
        signal_candles, daily = got
        return await asyncio.to_thread(EXIT_EVALUATORS[cfg["type"]], side, signal_candles, daily, cfg)

    async def execute(self, symbol: str, side: str, cfg: Dict, now_ms: Optional[int] = None) -> EntrySignalResult:
        now_ms = now_ms or int(time.time() * 1000)
        got = await self._candles(symbol, cfg, now_ms)
        if got is None:
            return NO_DATA
        signal_candles, daily = got
        if cfg.get("type") == "donchian":
            result = await asyncio.to_thread(evaluate_entry, side, signal_candles, daily, cfg)
            return await self._rank_filter(symbol, side, cfg, result, now_ms)

        trend_candles = None
        if cfg.get("trend_ema_period"):
            ttf = cfg.get("trend_timeframe", "D")
            raw_trend = await self.market_data.get_klines(symbol, ttf, TREND_CANDLES)
            if not raw_trend:
                return NO_DATA
            trend_candles = closed_candles(raw_trend, INTERVAL_MS[ttf], now_ms)

        # расчёт индикаторов (pandas) — в потоке: цикл событий тем временем раздаёт тики ботам
        result = await asyncio.to_thread(evaluate_entry, side, signal_candles, trend_candles, cfg)
        return await self._rank_filter(symbol, side, cfg, result, now_ms)
