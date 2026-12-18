"""
Линии индикаторов и точки сигналов бота для графика — чистая логика без I/O.

Считается теми же функциями, что и живой сигнал (supertrend, MRC, EMA-фильтр тренда, канал Donchian),
но по всей истории сразу: точка сигнала на баре i — это то, что evaluate_entry вернул бы, если бы
бар i был последней закрытой свечой. Это проверяет tests/test_chart_series.py.

Свечи — закрытые и незакрытая последняя (график живой), самая старая первой. Сигналы ставятся только
на закрытых барах сигнального ТФ.
"""
from bisect import bisect_right
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

from app.domain.signals.mrc import calculate_mrc
from app.domain.signals.supertrend import supertrend_line

INTERVAL_MS = {"1": 60_000, "3": 180_000, "5": 300_000, "15": 900_000, "30": 1_800_000,
               "60": 3_600_000, "120": 7_200_000, "240": 14_400_000, "D": 86_400_000}


def _frame(candles: List[Dict]) -> pd.DataFrame:
    return pd.DataFrame(candles, columns=["timestamp", "open", "high", "low", "close", "volume"])


def _closed_index(higher: List[Dict], higher_iv: int, bar_close_ms: int) -> int:
    """Индекс последней свечи старшего ТФ, закрытой к моменту bar_close_ms; −1 — ни одной."""
    opens = [c["timestamp"] for c in higher]
    return bisect_right(opens, bar_close_ms - higher_iv) - 1


def _line(lid: str, name: str, times: List[int], values, style: str = "line") -> Dict:
    pts = [{"time": t, "value": float(v)} for t, v in zip(times, values) if v is not None and np.isfinite(v)]
    return {"id": lid, "name": name, "style": style, "points": pts}


def _first_of_runs(flags: List[bool]) -> List[int]:
    """Сигнал-уровень (держится много баров подряд) → только первый бар каждой серии."""
    return [i for i, f in enumerate(flags) if f and (i == 0 or not flags[i - 1])]


def _trend_series(side: str, signal: List[Dict], s_iv: int, trend: Optional[List[Dict]], t_iv: int, cfg: Dict):
    """По каждому бару сигнального ТФ: (ok, ema_slow, ema_fast) по последней закрытой свече тренда —
    как _trend_filter в entry_signal. Без trend_ema_period — фильтр выключен (ok=True)."""
    slow_p, fast_p = cfg.get("trend_ema_period"), cfg.get("trend_ema_fast")
    n = len(signal)
    if not slow_p:
        return [True] * n, [None] * n, [None] * n
    if not trend:
        return [False] * n, [None] * n, [None] * n
    closes = _frame(trend)["close"]
    slow = closes.ewm(span=slow_p, adjust=False).mean().values
    fast = closes.ewm(span=fast_p, adjust=False).mean().values if fast_p else None
    oks, slows, fasts = [], [], []
    for c in signal:
        j = _closed_index(trend, t_iv, c["timestamp"] + s_iv)
        if j < 0 or j + 1 < slow_p:          # живой бот: «мало свечей для EMA» → сигнала нет
            oks.append(False), slows.append(None), fasts.append(None)
            continue
        close, ema = float(closes.iloc[j]), float(slow[j])
        ok = close > ema if side == "LONG" else close < ema
        f = float(fast[j]) if fast is not None else None
        if f is not None:
            ok = ok and (f > ema if side == "LONG" else f < ema)
        oks.append(ok), slows.append(ema), fasts.append(f)
    return oks, slows, fasts


def build_overlay(side: str, cfg: Dict, signal: List[Dict], trend: Optional[List[Dict]],
                  daily: Optional[List[Dict]], now_ms: int) -> Dict:
    """{lines: [...], signals: [{time, price, kind: entry|exit, reason}]} — время в мс открытия бара."""
    kind = cfg.get("type", "mrc")
    tf = cfg.get("timeframe", "15")
    s_iv = INTERVAL_MS[tf]
    times = [c["timestamp"] for c in signal]
    closed = [c["timestamp"] + s_iv <= now_ms for c in signal]
    df = _frame(signal)
    lines, signals = [], []

    def add_signal(i: int, what: str, reason: str):
        c = signal[i]
        price = c["low"] if (what == "entry") == (side == "LONG") else c["high"]
        signals.append({"time": c["timestamp"], "price": price, "kind": what, "reason": reason})

    if kind == "supertrend":
        period, mult = cfg.get("st_period", 10), cfg.get("st_mult", 3.0)
        direction, st = supertrend_line(df, period, mult)
        t_iv = INTERVAL_MS[cfg.get("trend_timeframe", "D")]
        oks, slows, fasts = _trend_series(side, signal, s_iv, trend, t_iv, cfg)
        want = 1 if side == "LONG" else -1
        up = np.where(direction == 1, st, np.nan)
        dn = np.where(direction == -1, st, np.nan)
        lines += [_line("st_up", f"Supertrend {period}/{mult:g} ↑", times, up),
                  _line("st_down", f"Supertrend {period}/{mult:g} ↓", times, dn)]
        ttf = cfg.get("trend_timeframe", "D")
        if cfg.get("trend_ema_period"):
            lines.append(_line("trend_ema_slow", f"EMA{cfg['trend_ema_period']} ({ttf})", times, slows, "step"))
        if cfg.get("trend_ema_fast"):
            lines.append(_line("trend_ema_fast", f"EMA{cfg['trend_ema_fast']} ({ttf})", times, fasts, "step"))
        min_bars = period * 3 + 2
        for i in range(1, len(signal)):
            # как evaluate_supertrend_entry: окно должно быть не короче period×3+2 свечей
            if closed[i] and i + 1 >= min_bars and direction[i] == want and direction[i - 1] == -want and oks[i]:
                add_signal(i, "entry", "разворот Supertrend, тренд по направлению")

    elif kind == "mrc":
        length = cfg.get("mrc_length", 200)
        mrc = calculate_mrc(df, length=length, inner_mult=cfg.get("mrc_inner_mult", 1.0),
                            outer_mult=cfg.get("mrc_outer_mult", 2.415), gradsize=cfg.get("mrc_gradsize", 0.5),
                            source=cfg.get("mrc_source", "hlc3"))
        warm = [i + 1 >= length for i in range(len(signal))]

        def masked(col):
            return [v if w else None for v, w in zip(mrc[col].values, warm)]
        lines += [_line("mrc_mean", "MRC средняя", times, masked("meanline")),
                  _line("mrc_up1", "MRC внутр. ↑", times, masked("upband1")),
                  _line("mrc_lo1", "MRC внутр. ↓", times, masked("loband1")),
                  _line("mrc_up2", "MRC внешн. ↑", times, masked("upband2")),
                  _line("mrc_lo2", "MRC внешн. ↓", times, masked("loband2"))]
        t_iv = INTERVAL_MS[cfg.get("trend_timeframe", "D")]
        oks, slows, _ = _trend_series(side, signal, s_iv, trend, t_iv, cfg)
        if cfg.get("trend_ema_period"):
            lines.append(_line("trend_ema_slow", f"EMA{cfg['trend_ema_period']} ({cfg.get('trend_timeframe', 'D')})",
                               times, slows, "step"))
        band = cfg.get("entry_band", 2)
        target = -band if side == "LONG" else band
        rz = mrc["risk_zone"].values
        hits = [bool(closed[i] and warm[i] and rz[i] == target and oks[i]) for i in range(len(signal))]
        for i in _first_of_runs(hits):
            add_signal(i, "entry", f"MRC зона {target}, тренд по направлению")

    elif kind == "donchian":
        d_iv = INTERVAL_MS["D"]
        days = cfg.get("donchian_entry_days", 20)
        ema_exit = cfg.get("donchian_exit_mode", "channel") == "ema"
        exit_days = cfg.get("donchian_exit_days", 10)
        exit_ema_p = cfg.get("exit_ema_period", 20)
        on_signal = cfg.get("donchian_channel", "daily") == "signal"
        trend_p = cfg.get("trend_ema_period") if cfg.get("donchian_trend_filter") else None
        exit_daily = cfg.get("exit_timeframe") == "D"
        daily = daily or []
        d_close = _frame(daily)["close"] if daily else None
        d_ema = d_close.ewm(span=exit_ema_p, adjust=False).mean().values if daily else []
        d_trend = d_close.ewm(span=trend_p, adjust=False).mean().values if daily and trend_p else []
        entry_lv, exit_lv, trend_lv, ent, ext = [], [], [], [], []
        for i, c in enumerate(signal):
            j = _closed_index(daily, d_iv, c["timestamp"] + s_iv)
            el = xl = tl = None
            if on_signal:
                if i >= days:
                    win = signal[i - days: i]
                    el = max(x["high"] for x in win) if side == "LONG" else min(x["low"] for x in win)
            elif j + 1 >= days:
                win = daily[j + 1 - days: j + 1]
                el = max(x["high"] for x in win) if side == "LONG" else min(x["low"] for x in win)
            trend_ok = True
            if trend_p:
                trend_ok = False
                if j + 1 >= trend_p:
                    tl = float(d_trend[j])
                    dc = daily[j]["close"]
                    trend_ok = dc > tl if side == "LONG" else dc < tl
            if ema_exit:
                if j + 1 >= exit_ema_p * 3:
                    xl = float(d_ema[j])
            elif j + 1 >= exit_days:
                win = daily[j + 1 - exit_days: j + 1]
                xl = min(x["low"] for x in win) if side == "LONG" else max(x["high"] for x in win)
            entry_lv.append(el), exit_lv.append(xl), trend_lv.append(tl)
            close = c["close"]
            # с atr_stop_mult живой бот без ATR (мало дневок) не входит
            atr_ok = not cfg.get("atr_stop_mult") or j + 1 >= cfg.get("atr_period", 14) + 1
            ent.append(bool(closed[i] and atr_ok and trend_ok and el is not None
                            and (close > el if side == "LONG" else close < el)))
            x_close = close
            if exit_daily:
                # выход проверяется только на закрытии дневки — по её close
                day_end = (c["timestamp"] + s_iv) % d_iv == 0
                x_close = daily[j]["close"] if day_end and j >= 0 else None
            ext.append(bool(closed[i] and xl is not None and x_close is not None
                            and (x_close < xl if side == "LONG" else x_close > xl)))
        unit = "св." if on_signal else "д"
        lines.append(_line("donchian_entry", f"Donchian {days}{unit} (вход)", times, entry_lv, "step"))
        if trend_p:
            lines.append(_line("trend_ema_slow", f"EMA{trend_p} (D)", times, trend_lv, "step"))
        lines.append(_line("donchian_exit", f"EMA{exit_ema_p} дневок (выход)" if ema_exit
                           else f"Donchian {exit_days}д (выход)", times, exit_lv, "step"))
        for i in _first_of_runs(ent):
            add_signal(i, "entry", f"close за каналом {days}{unit}")
        for i in _first_of_runs(ext):
            add_signal(i, "exit", "сигнал выхода")

    return {"lines": lines, "signals": signals}
