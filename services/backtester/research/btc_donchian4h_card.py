"""JSON бэктеста для карточки «BTC · Лонг · EMA200 + пробой Donchian 20 на 4h · стоп 2% · выход EMA20»
(backend/app/domain/ready_strategies/data/btc_donchian4h_ema.json) и ожидания бумажного форвард-теста.

Связка найдена в research/btc_search3.py (отбор на 2021-01 → 2024-07, подтверждение на споте
2018-03 → 2020-12, справочно 2024-07 → 2026-11). Расчёт — btc_search3.sim_single: один ордер на весь
депозит, стоп 2% от входа, выход по закрытию дневки ниже EMA20, вход на закрытии 4h.

Запуск (из services/backtester, PYTHONPATH=.:research:../../backend, заглушка модуля ta):
    python research/btc_donchian4h_card.py --out <файл.json> [--fresh <спот 15m csv>]
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

import btc_combo_search as b
import btc_combo_15m  # noqa: F401
import btc_search3 as s3
import donchian_pyramid as dp

SL = 2.0
DEPOSIT = 1000.0
START = pd.Timestamp('2021-01-01')


def run(path):
    df = s3.load(path, '1h')
    s3.set_data(df, '1h')
    sig = b.regime('ema200d', 1) & b.entry('dc20_4h', 1)
    xs = b.exit_signal('ema20d', 1)
    s3.DEPOSIT = DEPOSIT
    r, f, t = s3.sim_single(df, sig, SL, 0, 'LONG', xs, dp.FUNDING_PER_BAR)
    eq = pd.Series(DEPOSIT + r + f, index=df['timestamp'] + pd.Timedelta('1h'))
    trades = pd.DataFrame(t, columns=['entry', 'exit', 'orders', 'reason', 'pnl'])
    return eq, trades


def stats(eq, trades, a, z):
    e = eq[(eq.index >= a) & (eq.index < z)]
    e = DEPOSIT + e - e.iloc[0]
    peak = np.maximum.accumulate(e.values)
    dd = float(((peak - e.values) / peak).max() * 100)
    yrs = (e.index[-1] - e.index[0]).days / 365.25
    ann = float((e.iloc[-1] - DEPOSIT) / DEPOSIT * 100 / yrs)
    m = e.resample('ME').last()
    mret = (m.diff().fillna(m.iloc[0] - DEPOSIT) / DEPOSIT * 100)
    tr = trades[(trades.exit >= a) & (trades.exit < z)]
    months = yrs * 12
    return {
        'annual_return_pct': round(ann, 1), 'max_drawdown_pct': round(dd, 1), 'ratio': round(ann / dd, 2),
        'months_positive_pct': int(round((mret > 0).mean() * 100)), 'worst_month_pct': round(float(mret.min()), 1),
        'trades': int(len(tr)), 'trades_per_month': round(len(tr) / months, 1),
        'win_rate_pct': round(float((tr.pnl > 0).mean() * 100), 1) if len(tr) else 0.0,
    }, mret


def build(fresh_csv=None):
    eq, trades = run(dp.DATA / 'BTCUSDT_15m_binance_futures.csv')
    eq = eq[eq.index >= START]
    eq = DEPOSIT + eq - eq.iloc[0]
    trades = trades[trades.exit >= START]
    end = eq.index[-1]
    peak = np.maximum.accumulate(eq.values)
    dd = pd.Series((peak - eq.values) / peak * 100, index=eq.index)
    years = (end - eq.index[0]).days / 365.25
    total = float(eq.iloc[-1] - DEPOSIT) / DEPOSIT * 100

    def pct_between(a, z):
        x = eq[(eq.index >= pd.Timestamp(a)) & (eq.index < pd.Timestamp(z))]
        before = eq[eq.index < pd.Timestamp(a)]
        start = float(before.iloc[-1]) if len(before) else DEPOSIT
        return round((float(x.iloc[-1]) - start) / DEPOSIT * 100, 1)

    hours = (trades.exit - trades.entry).dt.total_seconds() / 3600
    train, _ = stats(eq, trades, START, dp.SPLIT)
    hold, _ = stats(eq, trades, dp.SPLIT, end + pd.Timedelta('1h'))
    full, mret = stats(eq, trades, START, end + pd.Timedelta('1h'))
    monthly = pd.DataFrame({'equity': eq, 'dd': dd}).resample('ME').last()
    out = {
        'params': {
            'symbols': ['BTCUSDT'], 'side': 'LONG', 'timeframe': '4h',
            'donchian': {'entry_bars': 20, 'timeframe': '4h'},
            'trend_filter': {'ema': 200, 'timeframe': '1D'},
            'exit': {'type': 'ema', 'period': 20, 'timeframe': '1D', 'checked_on': 'daily close'},
            'stop': {'percent': SL},
            'order_count': 1, 'deposit': DEPOSIT, 'position_usdt': DEPOSIT,
        },
        'period': {'start': str(START.date()), 'end': str(end.date())},
        'metrics': {
            'total_return_pct': round(total, 1),
            'avg_annual_return_pct': round(total / years, 1),
            'max_drawdown_pct': round(float(dd.max()), 1),
            'trades': int(len(trades)),
            'win_rate_pct': round(float((trades.pnl > 0).mean() * 100), 1),
            'stops': int((trades.reason == 'stop').sum()),
            'full_grid_fills': int(len(trades)),
            'avg_trade_hours': round(float(hours.mean()), 1),
            'max_trade_days': round(float(hours.max() / 24), 1),
            'liquidations': 0,
            'period_2021_2023_pct': pct_between('2021-01-01', '2024-01-01'),
            'period_2024_2026_pct': pct_between('2024-01-01', '2027-01-01'),
            'train': train, 'holdout': hold,
        },
        'yearly': [{'year': int(y), 'return_pct': pct_between(f'{y}-01-01', f'{y + 1}-01-01')}
                   for y in range(START.year, end.year + 1)],
        'equity_curve': [{'date': str(i.date()), 'equity': round(float(r.equity), 2),
                          'drawdown_pct': round(float(r.dd), 1)} for i, r in monthly.iterrows()],
    }
    q = mret.rolling(3).sum().dropna()
    expect = {
        **{k: full[k] for k in ('annual_return_pct', 'max_drawdown_pct', 'worst_month_pct',
                                'months_positive_pct', 'trades_per_month', 'win_rate_pct')},
        'month_p5_pct': round(float(mret.quantile(0.05)), 1),
        'month_median_pct': round(float(mret.median()), 1),
        'month_p95_pct': round(float(mret.quantile(0.95)), 1),
        'three_months_normal_pct': [round(float(q.quantile(0.05)), 1), round(float(q.quantile(0.95)), 1)],
        'worst_three_months_history_pct': round(float(q.min()), 1),
        'avg_trade_days': round(float(hours.mean() / 24), 1),
        'stop_share_pct': round(float((trades.reason == 'stop').mean() * 100), 0),
    }
    fresh = None
    if fresh_csv:
        feq, ftr = run(fresh_csv)
        fresh, _ = stats(feq, ftr, s3.FRESH_START, feq.index[-1])
    return out, expect, fresh


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    ap.add_argument('--fresh')
    a = ap.parse_args()
    out, expect, fresh = build(a.fresh)
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=1))
    print(json.dumps({'metrics': out['metrics'], 'yearly': out['yearly'], 'expect': expect, 'fresh_2018_2020': fresh},
                     ensure_ascii=False, indent=1))
