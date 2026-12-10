"""
Скринер волатильных монет (перенесён из сервиса signals в терминал). Чистые функции.

Метрики:
- avg_candle_pct — средний размер минутной свечи (high-low)/low за последние CANDLE_WINDOW минут;
- vol_1h_pct — какая доля оборота за 24 ч прошла за последний закрытый час (норма ≈ 4.2% = 1/24);
- range_pct — где цена в дневном диапазоне: 0% — на лоу, 100% — на хае.

Режим (матрица из анализа скринера):
- PUMPING  — vol_1h ≥ 15% и range ≥ 70%: памп идёт, лонг вдогонку опасен;
- DUMPING  — vol_1h ≥ 15% и range ≤ 30%: слив с объёмом, смотреть шорт;
- TURNING  — vol_1h ≥ 15% и range 40–60%: разворот, ждать направления;
- COOLING  — vol_1h < 5%: объём ушёл, монета остывает;
- иначе None.
"""
from typing import Dict, List, Optional

CANDLE_WINDOW = 20
ATR_PERIOD = 14
MIN_AVG_CANDLE_PCT = 0.5  # ниже — монета неволатильна, в скринер не попадает
HOT_VOL_1H = 15.0
COLD_VOL_1H = 5.0


def regime(vol_1h_pct: Optional[float], range_pct: Optional[float]) -> Optional[str]:
    if vol_1h_pct is None:
        return None
    if vol_1h_pct < COLD_VOL_1H:
        return "COOLING"
    if vol_1h_pct < HOT_VOL_1H or range_pct is None:
        return None
    if range_pct >= 70:
        return "PUMPING"
    if range_pct <= 30:
        return "DUMPING"
    if 40 <= range_pct <= 60:
        return "TURNING"
    return None


def analyze(ticker: Dict, candles_1m: List[Dict], turnover_1h: Optional[float],
            min_avg_candle_pct: float = MIN_AVG_CANDLE_PCT) -> Optional[Dict]:
    """ticker — строка tickers Bybit; candles_1m — минутки по возрастанию времени;
    turnover_1h — оборот (USDT) последнего закрытого часа. Неволатильная монета — None."""
    if len(candles_1m) < ATR_PERIOD + 1:
        return None
    window = candles_1m[-CANDLE_WINDOW:]
    sizes = [(c["high"] - c["low"]) / c["low"] * 100 for c in window if c["low"] > 0]
    avg = sum(sizes) / len(sizes) if sizes else 0.0
    if avg < min_avg_candle_pct:
        return None
    tail = candles_1m[-(ATR_PERIOD + 1):]
    trs = [max(b["high"] - b["low"], abs(b["high"] - a["close"]), abs(b["low"] - a["close"]))
           for a, b in zip(tail, tail[1:])]
    atr = sum(trs) / len(trs)

    f = lambda k: float(ticker.get(k) or 0)  # noqa: E731
    last, high, low, turnover_24h = f("lastPrice"), f("highPrice24h"), f("lowPrice24h"), f("turnover24h")
    range_pct = round((last - low) / (high - low) * 100, 1) if high > low else None
    vol_1h_pct = round(turnover_1h / turnover_24h * 100, 2) if turnover_1h is not None and turnover_24h else None
    return {
        "symbol": ticker["symbol"], "last_price": last,
        "avg_candle_pct": round(avg, 3), "atr_pct": round(atr / last * 100, 3) if last else None,
        "change_24h_pct": round(f("price24hPcnt") * 100, 2),
        "high_24h": high, "low_24h": low, "range_pct": range_pct,
        "turnover_24h": turnover_24h, "turnover_1h": turnover_1h, "vol_1h_pct": vol_1h_pct,
        "open_interest": f("openInterestValue"), "funding_rate": f("fundingRate"),
        "regime": regime(vol_1h_pct, range_pct),
        "volatile": avg >= MIN_AVG_CANDLE_PCT,
    }
