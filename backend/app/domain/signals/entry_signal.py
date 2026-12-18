"""
Сигналы входа — чистая логика без I/O:
  - «MRC + фильтр тренда» (services/backtester/research/mrc_dca_trend_long.py);
  - «разворот Supertrend + режим тренда» (services/backtester/research/trend_pullback_pyramid.py);
  - «пробой канала Donchian по дневкам» (services/backtester/research/long_trend_classic.py, V2):
    вход — close сигнальной свечи выше максимума N закрытых дневок, выход — close ниже минимума M дневок;
    вариант «один вход» (research/donchian_single_entry.py, T3): выход — close ниже EMA20 закрытых дневок,
    стоп — 1.5 ATR14 дневок от входа (ATR считается здесь, на сигнале входа).

На вход только ЗАКРЫТЫЕ свечи (самая старая первой). Решение принимается по
последней закрытой свече сигнального ТФ и последней закрытой свече трендового ТФ —
так же, как в бэктесте.
"""
from dataclasses import dataclass
from typing import Dict, List, Optional

import pandas as pd

from app.domain.signals.mrc import calculate_mrc
from app.domain.signals.supertrend import supertrend_direction


@dataclass
class EntrySignalResult:
    triggered: bool
    risk_zone: Optional[int] = None
    trend_ok: Optional[bool] = None
    trend_close: Optional[float] = None
    trend_ema: Optional[float] = None
    reason: str = ""
    # биржа не отдала свечи (ошибка/таймаут) — планировщик повторит проверку той же свечи
    data_missing: bool = False
    # ATR закрытых дневок в % от цены (только Donchian с atr_stop_mult) — для стопа и размера на входе
    atr_pct: Optional[float] = None


def _frame(candles: List[Dict]) -> pd.DataFrame:
    return pd.DataFrame(candles, columns=["timestamp", "open", "high", "low", "close", "volume"])


def _trend_filter(side: str, trend_candles: Optional[List[Dict]], cfg: Dict):
    """Фильтр тренда по последней закрытой свече трендового ТФ.
    LONG: close > EMA(trend_ema_period) и, если задан trend_ema_fast, EMA fast > EMA slow;
    SHORT — зеркально. Без trend_ema_period фильтр выключен.
    Возвращает (trend_ok, close, ema) или строку-причину, если свечей мало."""
    ema_period = cfg.get("trend_ema_period")
    if not ema_period:
        return True, None, None
    if not trend_candles or len(trend_candles) < ema_period:
        return f"мало свечей для EMA{ema_period}"
    closes = _frame(trend_candles)["close"]
    ema = float(closes.ewm(span=ema_period, adjust=False).mean().iloc[-1])
    close = float(closes.iloc[-1])
    ok = close > ema if side == "LONG" else close < ema
    fast_period = cfg.get("trend_ema_fast")
    if fast_period:
        fast = float(closes.ewm(span=fast_period, adjust=False).mean().iloc[-1])
        ok = ok and (fast > ema if side == "LONG" else fast < ema)
    return ok, close, ema


def evaluate_mrc_entry(
    side: str,
    signal_candles: List[Dict],
    trend_candles: Optional[List[Dict]],
    cfg: Dict,
) -> EntrySignalResult:
    length = cfg.get("mrc_length", 200)
    if len(signal_candles) < length:
        return EntrySignalResult(False, reason=f"мало свечей для MRC: {len(signal_candles)} < {length}")

    mrc = calculate_mrc(
        _frame(signal_candles),
        length=length,
        inner_mult=cfg.get("mrc_inner_mult", 1.0),
        outer_mult=cfg.get("mrc_outer_mult", 2.415),
        gradsize=cfg.get("mrc_gradsize", 0.5),
        source=cfg.get("mrc_source", "hlc3"),
    )
    risk_zone = int(mrc["risk_zone"].iloc[-1])
    band = cfg.get("entry_band", 2)
    zone_hit = risk_zone == (-band if side == "LONG" else band)

    trend = _trend_filter(side, trend_candles, cfg)
    if isinstance(trend, str):
        return EntrySignalResult(False, risk_zone=risk_zone, reason=trend)
    trend_ok, trend_close, trend_ema = trend

    triggered = zone_hit and trend_ok
    if triggered:
        reason = "сигнал"
    elif not zone_hit:
        reason = f"risk_zone={risk_zone}"
    else:
        reason = "тренд против направления"
    return EntrySignalResult(triggered, risk_zone, trend_ok, trend_close, trend_ema, reason)


def evaluate_supertrend_entry(
    side: str,
    signal_candles: List[Dict],
    trend_candles: Optional[List[Dict]],
    cfg: Dict,
) -> EntrySignalResult:
    """Сигнал — Supertrend сигнального ТФ развернулся в сторону сделки ровно
    на последней закрытой свече, и тренд старшего ТФ в ту же сторону."""
    period = cfg.get("st_period", 10)
    if len(signal_candles) < period * 3 + 2:
        return EntrySignalResult(False, reason=f"мало свечей для Supertrend: {len(signal_candles)}")

    direction = supertrend_direction(_frame(signal_candles), period, cfg.get("st_mult", 3.0))
    want = 1 if side == "LONG" else -1
    # bool(): иначе numpy.bool_ утекает в triggered → last_result → JSON bots-health (500)
    flipped = bool(direction[-1] == want and direction[-2] == -want)

    trend = _trend_filter(side, trend_candles, cfg)
    if isinstance(trend, str):
        return EntrySignalResult(False, reason=trend)
    trend_ok, trend_close, trend_ema = trend

    triggered = flipped and trend_ok
    if triggered:
        reason = "сигнал"
    elif not flipped:
        reason = f"supertrend={int(direction[-1])}, разворота нет"
    else:
        reason = "тренд против направления"
    return EntrySignalResult(triggered, None, trend_ok, trend_close, trend_ema, reason)


def _donchian_level(daily: Optional[List[Dict]], days: int, kind: str):
    """Максимум high (kind="high") или минимум low последних days ЗАКРЫТЫХ дневок; None — мало свечей."""
    if not daily or len(daily) < days:
        return None
    window = daily[-days:]
    return max(c["high"] for c in window) if kind == "high" else min(c["low"] for c in window)


def atr_pct(daily: Optional[List[Dict]], period: int) -> Optional[float]:
    """Среднее за period закрытых дневок true range / close, в % — как в исследовании:
    TR = max(high−low, |high−prev close|, |low−prev close|), ATR = rolling(period).mean() от TR/close."""
    if not daily or len(daily) < period + 1:
        return None
    vals = []
    for prev, c in zip(daily[-period - 1:-1], daily[-period:]):
        tr = max(c["high"] - c["low"], abs(c["high"] - prev["close"]), abs(c["low"] - prev["close"]))
        vals.append(tr / c["close"])
    return sum(vals) / period * 100


def evaluate_donchian_entry(
    side: str,
    signal_candles: List[Dict],
    trend_candles: Optional[List[Dict]],
    cfg: Dict,
) -> EntrySignalResult:
    """LONG: close последней закрытой свечи сигнального ТФ выше максимума donchian_entry_days
    закрытых дневок (SHORT — ниже минимума). Условие уровня, не пересечения: как в бэктесте,
    после выхода бот снова входит, если цена всё ещё выше канала.
    donchian_channel=signal — канал по donchian_entry_days предыдущим закрытым свечам сигнального ТФ;
    donchian_trend_filter — ещё и close последней закрытой дневки по нужную сторону EMA(trend_ema_period)."""
    days = cfg.get("donchian_entry_days", 20)
    if not signal_candles:
        return EntrySignalResult(False, reason="нет закрытых свечей")
    on_signal = cfg.get("donchian_channel", "daily") == "signal"
    if on_signal:
        level = _donchian_level(signal_candles[:-1], days, "high" if side == "LONG" else "low")
        unit = "св."
    else:
        level = _donchian_level(trend_candles, days, "high" if side == "LONG" else "low")
        unit = "д"
    if level is None:
        return EntrySignalResult(False, reason=f"мало свечей для канала {days}{unit}")
    close = float(signal_candles[-1]["close"])
    hit = close > level if side == "LONG" else close < level
    reason = "сигнал" if hit else f"close {close:g} {'≤' if side == 'LONG' else '≥'} канал {days}{unit} {level:g}"
    trend_ok = None
    if cfg.get("donchian_trend_filter"):
        trend = _trend_filter(side, trend_candles, cfg)
        if isinstance(trend, str):
            return EntrySignalResult(False, reason=trend)
        trend_ok = trend[0]
        if hit and not trend_ok:
            hit, reason = False, "тренд против направления"
    atr = None
    if cfg.get("atr_stop_mult"):
        atr = atr_pct(trend_candles, cfg.get("atr_period", 14))
        if atr is None:
            return EntrySignalResult(False, reason="мало дневных свечей для ATR")
    return EntrySignalResult(bool(hit), None, trend_ok, close, float(level), reason, atr_pct=atr)


def evaluate_donchian_exit(side: str, signal_candles: List[Dict], daily: Optional[List[Dict]],
                           cfg: Dict) -> EntrySignalResult:
    """Выход: LONG — close последней закрытой свечи ниже минимума donchian_exit_days закрытых дневок
    (SHORT — выше максимума); donchian_exit_mode=ema — ниже EMA(exit_ema_period) закрытых дневок.
    trend_ema в результате — уровень выхода."""
    if not signal_candles:
        return EntrySignalResult(False, reason="нет закрытых свечей")
    if cfg.get("donchian_exit_mode", "channel") == "ema":
        period = cfg.get("exit_ema_period", 20)
        if not daily or len(daily) < period * 3:
            return EntrySignalResult(False, reason=f"мало дневных свечей для EMA{period}")
        level = float(_frame(daily)["close"].ewm(span=period, adjust=False).mean().iloc[-1])
    else:
        days = cfg.get("donchian_exit_days", 10)
        level = _donchian_level(daily, days, "low" if side == "LONG" else "high")
        if level is None:
            return EntrySignalResult(False, reason=f"мало дневных свечей для канала {days} дней")
    close = float(signal_candles[-1]["close"])
    hit = close < level if side == "LONG" else close > level
    reason = "выход" if hit else f"держим: close {close:g}, выход за {level:g}"
    return EntrySignalResult(bool(hit), None, None, close, float(level), reason)


EVALUATORS = {"mrc": evaluate_mrc_entry, "supertrend": evaluate_supertrend_entry,
              "donchian": evaluate_donchian_entry}
EXIT_EVALUATORS = {"donchian": evaluate_donchian_exit}


def has_signal_exit(cfg: Optional[Dict]) -> bool:
    return bool(cfg) and cfg.get("type") in EXIT_EVALUATORS


def evaluate_entry(side: str, signal_candles: List[Dict], trend_candles: Optional[List[Dict]],
                   cfg: Dict) -> EntrySignalResult:
    return EVALUATORS[cfg.get("type", "mrc")](side, signal_candles, trend_candles, cfg)


def closed_candles(candles: List[Dict], interval_ms: int, now_ms: int) -> List[Dict]:
    """Сортирует по времени и отбрасывает ещё не закрытую свечу."""
    ordered = sorted(candles, key=lambda c: c["timestamp"])
    return [c for c in ordered if c["timestamp"] + interval_ms <= now_ms]
