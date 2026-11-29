"""Сверка живого «Donchian · один вход» (entry_signal.py: выход по EMA20, ATR для стопа) с исследованием
(donchian_single_entry.prep / T3) на тех же свечах: для случайных часов — закрытые дневки, как их видит
планировщик (последние 250, как запрашивает check_entry_signal), и сравнение выхода и ATR.

Запуск (из services/backtester, PYTHONPATH=.:research:../../backend):
    python research/verify_donchian_ema_live.py
"""
import numpy as np
import pandas as pd

import donchian_single_entry as dse
import long_trend_classic as lt
from app.domain.signals.entry_signal import evaluate_donchian_entry, evaluate_donchian_exit

CFG = {"type": "donchian", "timeframe": "60", "donchian_entry_days": 20, "donchian_exit_mode": "ema",
       "exit_ema_period": 20, "atr_stop_mult": 1.5, "atr_period": 14}
rng = np.random.default_rng(0)
total = bad_exit = bad_entry = 0
atr_err = []
for coin in lt.COINS:
    h1 = lt.load(coin)
    p = dse.prep(h1)
    d = lt.ohlc(h1.reset_index(), "1D")
    d_rows = [{"timestamp": int(t.value // 10**6), "open": r.open, "high": r.high, "low": r.low, "close": r.close}
              for t, r in d.iterrows()]
    d_ts = np.array([r["timestamp"] for r in d_rows])
    for i in rng.choice(np.arange(24 * 300, len(h1)), 1500, replace=False):
        bar_close_ms = int((h1.index[i] + pd.Timedelta("1h")).value // 10**6)
        closed_days = [d_rows[k] for k in np.where(d_ts + 86_400_000 <= bar_close_ms)[0][-250:]]
        c = float(h1["close"].iloc[i])
        sig = [{"close": c}]
        x = evaluate_donchian_exit("LONG", sig, closed_days, CFG).triggered
        e = evaluate_donchian_entry("LONG", sig, closed_days, CFG)
        total += 1
        bad_exit += x != bool(c < p["ema20"][i])
        bad_entry += e.triggered != bool(c > p["hi20"][i])
        if not np.isnan(p["atr"][i]):
            atr_err.append(abs(e.atr_pct / (p["atr"][i] * 100) - 1))
print(f"проверено {total} часов: расхождений выхода {bad_exit}, входа {bad_entry}, "
      f"ATR: макс. отн. ошибка {max(atr_err):.2e}")
