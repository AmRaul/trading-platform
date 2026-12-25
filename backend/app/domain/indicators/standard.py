"""
Индикаторы графика терминала — по формулам Pine Script (TradingView), чтобы числа совпадали
с TradingView на тех же свечах. MRC и Supertrend — код живых сигналов ботов (app/domain/signals),
чтобы график показывал ровно то, по чему торгуют боты.

Pine-детали, которые обычно расходятся:
- ta.ema и ta.rma начинаются с SMA первых length значений, а не с первого значения;
- ta.stdev (в Bollinger) — по генеральной совокупности (делитель N, не N−1);
- ta.rsi считает средние через RMA (Уайлдер), не SMA.
На прогреве (меньше length баров) значения нет — как na в Pine.

Спецификация — строка «имя:параметры» через запятую: ema:20,bb:20:2,rsi:14,mrc:200.
"""
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

from app.domain.signals.mrc import calculate_mrc
from app.domain.signals.supertrend import supertrend_line

MAX_LENGTH = 1000


def pine_ma(src: np.ndarray, length: int, alpha: float) -> np.ndarray:
    """Рекурсивная средняя Pine: старт — SMA первых length валидных значений, дальше alpha-сглаживание."""
    out = np.full(len(src), np.nan)
    valid = np.where(~np.isnan(src))[0]
    if len(valid) < length:
        return out
    start = valid[0]
    seed_end = start + length - 1
    if np.isnan(src[start:seed_end + 1]).any():
        return out
    out[seed_end] = src[start:seed_end + 1].mean()
    for i in range(seed_end + 1, len(src)):
        out[i] = alpha * src[i] + (1 - alpha) * out[i - 1] if not np.isnan(src[i]) else out[i - 1]
    return out


def ema(src: np.ndarray, length: int) -> np.ndarray:
    return pine_ma(src, length, 2.0 / (length + 1))


def rma(src: np.ndarray, length: int) -> np.ndarray:
    return pine_ma(src, length, 1.0 / length)


def sma(src: np.ndarray, length: int) -> np.ndarray:
    return pd.Series(src).rolling(length).mean().values


def bollinger(close: np.ndarray, length: int, mult: float):
    s = pd.Series(close)
    basis = s.rolling(length).mean()
    dev = s.rolling(length).std(ddof=0) * mult
    return basis.values, (basis + dev).values, (basis - dev).values


def rsi(close: np.ndarray, length: int) -> np.ndarray:
    ch = np.diff(close, prepend=np.nan)
    up = rma(np.where(np.isnan(ch), np.nan, np.maximum(ch, 0)), length)
    dn = rma(np.where(np.isnan(ch), np.nan, np.maximum(-ch, 0)), length)
    with np.errstate(divide="ignore", invalid="ignore"):
        out = np.where(dn == 0, 100.0, np.where(up == 0, 0.0, 100 - 100 / (1 + up / dn)))
    out[np.isnan(up) | np.isnan(dn)] = np.nan
    return out


def true_range(df: pd.DataFrame) -> np.ndarray:
    prev = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"], (df["high"] - prev).abs(), (df["low"] - prev).abs()], axis=1).max(axis=1)
    tr.iloc[0] = np.nan  # ta.tr на первом баре — na
    return tr.values


def atr(df: pd.DataFrame, length: int) -> np.ndarray:
    return rma(true_range(df), length)


def _params(parts: List[str], defaults: List[float]) -> List[float]:
    vals = [float(p) for p in parts] + defaults[len(parts):]
    return vals[:len(defaults)]


def _length(v: float) -> int:
    n = int(v)
    if not 1 <= n <= MAX_LENGTH:
        raise ValueError(f"длина от 1 до {MAX_LENGTH}")
    return n


def _line(key: str, name: str, pane: str, values: np.ndarray, times: List[int], color: Optional[str] = None,
          style: str = "line") -> Dict:
    pts = [{"time": t, "value": float(v)} for t, v in zip(times, values) if v is not None and np.isfinite(v)]
    return {"key": key, "name": name, "pane": pane, "color": color, "style": style, "points": pts}


INDICATORS = {
    "ema": "EMA (длина)", "sma": "SMA (длина)", "bb": "Bollinger (длина, множитель)", "rsi": "RSI (длина)",
    "atr": "ATR (длина)", "st": "Supertrend (период, множитель) — код ботов", "mrc": "MRC (длина) — код ботов",
    "donchian": "Donchian (длина)", "vwap": "VWAP за сутки UTC",
    "cvd": "CVD — накопленная дельта тейкеров Binance", "big": "Крупные сделки Bybit",
}
FLOW = ("cvd", "big")   # не из свечей: считает маршрут терминала (adapters/binance_flow, application/big_trades)


def compute(df: pd.DataFrame, spec: str) -> List[Dict]:
    """df: timestamp (ms), open, high, low, close, volume — по возрастанию времени.
    Возвращает линии: {key, name, pane: price|<свой>, color, style, points[{time(ms), value}]}."""
    times = [int(t) for t in df["timestamp"]]
    close = df["close"].values.astype(float)
    out: List[Dict] = []
    for item in [s.strip() for s in spec.split(",") if s.strip()]:
        name, *parts = item.split(":")
        name = name.lower()
        if name not in INDICATORS:
            raise ValueError(f"неизвестный индикатор {name!r}; есть: {', '.join(INDICATORS)}")
        if name in FLOW:
            continue
        if name in ("ema", "sma"):
            n = _length(_params(parts, [20])[0])
            vals = ema(close, n) if name == "ema" else sma(close, n)
            out.append(_line(item, f"{name.upper()} {n}", "price", vals, times))
        elif name == "bb":
            n, m = _params(parts, [20, 2])
            n = _length(n)
            basis, up, lo = bollinger(close, n, m)
            out += [_line(f"{item}:basis", f"BB {n} средняя", "price", basis, times, "#f59e0b"),
                    _line(f"{item}:up", f"BB {n} верх", "price", up, times, "#38bdf8"),
                    _line(f"{item}:lo", f"BB {n} низ", "price", lo, times, "#38bdf8")]
        elif name == "rsi":
            n = _length(_params(parts, [14])[0])
            out.append(_line(item, f"RSI {n}", "rsi", rsi(close, n), times, "#a78bfa"))
        elif name == "atr":
            n = _length(_params(parts, [14])[0])
            out.append(_line(item, f"ATR {n}", "atr", atr(df, n), times, "#f472b6"))
        elif name == "st":
            p, m = _params(parts, [10, 3])
            trend, line = supertrend_line(df, _length(p), m)
            up = np.where(trend == 1, line, np.nan)
            dn = np.where(trend == -1, line, np.nan)
            out += [_line(f"{item}:up", f"Supertrend {int(p)}/{m:g} ↑", "price", up, times, "#22c55e"),
                    _line(f"{item}:dn", f"Supertrend {int(p)}/{m:g} ↓", "price", dn, times, "#ef4444")]
        elif name == "mrc":
            n = _length(_params(parts, [200])[0])
            mrc = calculate_mrc(df, length=n)
            warm = np.arange(len(df)) + 1 >= n
            for col, label, color in (("meanline", "средняя", "#e5e7eb"), ("upband1", "внутр. ↑", "#64748b"),
                                      ("loband1", "внутр. ↓", "#64748b"), ("upband2", "внешн. ↑", "#f97316"),
                                      ("loband2", "внешн. ↓", "#22d3ee")):
                vals = np.where(warm, mrc[col].values, np.nan)
                out.append(_line(f"{item}:{col}", f"MRC {n} {label}", "price", vals, times, color))
        elif name == "donchian":
            n = _length(_params(parts, [20])[0])
            hi = df["high"].rolling(n).max().values
            lo = df["low"].rolling(n).min().values
            out += [_line(f"{item}:hi", f"Donchian {n} верх", "price", hi, times, "#22c55e"),
                    _line(f"{item}:lo", f"Donchian {n} низ", "price", lo, times, "#ef4444")]
        elif name == "vwap":
            tp = (df["high"] + df["low"] + df["close"]).values / 3
            vol = df["volume"].values.astype(float)
            day = (df["timestamp"] // 86_400_000).values
            pv = pd.Series(tp * vol).groupby(day).cumsum().values
            vv = pd.Series(vol).groupby(day).cumsum().values
            with np.errstate(divide="ignore", invalid="ignore"):
                out.append(_line(item, "VWAP", "price", np.where(vv > 0, pv / vv, np.nan), times, "#eab308"))
    return out
