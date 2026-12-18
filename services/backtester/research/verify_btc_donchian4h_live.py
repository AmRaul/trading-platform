"""Сверка живого сигнала «BTC · EMA200 дневок + пробой Donchian 20 на 4h · выход EMA20 дневок»
(entry_signal.py: donchian_channel=signal, donchian_trend_filter, exit_timeframe=D) с исследованием
(btc_combo_search: regime ema200d & entry dc20_4h, exit_signal ema20d) на тех же свечах.

Для случайных закрытий 4h — закрытые 4h-свечи (последние 1000, как SIGNAL_CANDLES) и закрытые дневки
(последние 1000 — с фильтром check_entry_signal берёт TREND_CANDLES), сравнение входа; для случайных
закрытий дня — сравнение выхода.

Запуск (из services/backtester, PYTHONPATH=.:research:../../backend):
    python research/verify_btc_donchian4h_live.py
"""
import numpy as np
import pandas as pd

import btc_combo_search as b
import btc_combo_15m  # noqa: F401  (frame с 15m/1h/4h/1d)
import donchian_pyramid as dp
from app.domain.signals.entry_signal import evaluate_donchian_entry, evaluate_donchian_exit

CFG = {"type": "donchian", "timeframe": "240", "donchian_entry_days": 20, "donchian_channel": "signal",
       "donchian_trend_filter": True, "trend_ema_period": 200, "donchian_exit_mode": "ema",
       "exit_ema_period": 20, "exit_timeframe": "D"}

b.DF = dp.load_1h('BTC')
b.BAR_CLOSE = b.DF['timestamp'] + pd.Timedelta('1h')
sig = b.regime('ema200d', 1) & b.entry('dc20_4h', 1)
xs = b.exit_signal('ema20d', 1)
bar_close = b.BAR_CLOSE.values.astype('datetime64[ms]').astype(np.int64)


def rows(x):
    return [{"timestamp": int(t.value // 10**6), "open": r.open, "high": r.high, "low": r.low, "close": r.close}
            for t, r in x.iterrows()]


h4, d1 = rows(b.frame('4h')), rows(b.frame('1d'))
h4_ts = np.array([r["timestamp"] for r in h4])
d1_ts = np.array([r["timestamp"] for r in d1])


def closed(rs, ts, iv, at, n):
    return [rs[k] for k in np.where(ts + iv <= at)[0][-n:]]


rng = np.random.default_rng(0)
idx4 = np.where(bar_close % 14_400_000 == 0)[0]
idx4 = idx4[idx4 > 24 * 260]
idxd = np.where(bar_close % 86_400_000 == 0)[0]
idxd = idxd[idxd > 24 * 260]
bad_e = bad_x = 0
pick4 = rng.choice(idx4, min(4000, len(idx4)), replace=False)
for i in pick4:
    at = int(bar_close[i])
    e = evaluate_donchian_entry("LONG", closed(h4, h4_ts, 14_400_000, at, 1000),
                                closed(d1, d1_ts, 86_400_000, at, 1000), CFG)
    bad_e += e.triggered != bool(sig[i])
for i in idxd:
    at = int(bar_close[i])
    day = closed(d1, d1_ts, 86_400_000, at, 1000)
    x = evaluate_donchian_exit("LONG", day[-1:], day, CFG)
    bad_x += x.triggered != bool(xs[i])
print(f"входов проверено {len(pick4)} (сигналов {int(sig[pick4].sum())}): расхождений {bad_e}; "
      f"выходов {len(idxd)} (сигналов {int(xs[idxd].sum())}): расхождений {bad_x}")
