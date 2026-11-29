"""Стоп от ATR и размер из риска на входе по сигналу (research/donchian_single_entry.py).

Стоп = atr_stop_mult × ATR% закрытых дневок от цены входа — считается один раз на сделку и не двигается
(у бота sl_initial = None, поэтому пересчёт стопа на тиках его не трогает: LONG-стоп только растёт).
Объём = risk_per_trade_usdt / стоп%, но не больше entry_size_usdt (потолок).
"""
from typing import Dict, Optional, Union

MIN_ENTRY_USDT = 10.0


def atr_entry_sizing(config: Dict, atr_pct: Optional[float]) -> Union[Dict, str]:
    """{} — у бота нет стопа от ATR (вход как раньше); {"size_usdt", "sl_percent"} — параметры сделки;
    строка — причина не входить (стоп нельзя посчитать — без стопа такую сделку не открываем)."""
    sig = (config or {}).get("entry_signal") or {}
    mult = sig.get("atr_stop_mult")
    if not mult:
        return {}
    if not atr_pct or atr_pct <= 0:
        return "нет ATR для стопа — вход пропущен"
    sl_percent = round(mult * atr_pct, 4)
    size = float(config["entry_size_usdt"])
    risk = sig.get("risk_per_trade_usdt")
    if risk:
        size = min(size, risk / (sl_percent / 100))
    if size < MIN_ENTRY_USDT:
        return f"объём {size:.2f} USDT меньше минимума {MIN_ENTRY_USDT:g}"
    return {"size_usdt": round(size, 2), "sl_percent": sl_percent}
