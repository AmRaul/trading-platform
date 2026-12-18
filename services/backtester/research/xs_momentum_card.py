"""JSON бэктеста для карточки «Нейтральный · моментум 28 дней · лонг сильных / шорт слабых · 27 монет»
(backend/app/domain/ready_strategies/data/xs_momentum_28.json) и ожидания бумажного форвард-теста.

Расчёт — xs_neutral.py, вариант MOM28, на вселенной живого бота (без TON: на Bybit не торгуется).
Equity без реинвестирования: депозит $1000, объём корзины $1000 (по $500 в лонгах и шортах).
Сделка — непрерывное удержание монеты в одной стороне между ребалансировками.

Запуск (из services/backtester, PYTHONPATH=.:research):
    python research/xs_momentum_card.py --out <файл.json>
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

import xs_neutral as x

DEPOSIT = 1000.0
LIVE_COINS = [c for c in x.COINS if c != 'TON']


def legs(w, px, fu):
    """Сделки: непрерывные отрезки одной стороны по монете → (монета, сторона, вход, выход, pnl доля депозита)."""
    ret = px.pct_change(fill_method=None).fillna(0.0)
    held = w.shift(1).fillna(0.0)
    contrib = held * ret - held * fu
    cost = (w - w.shift(1).fillna(0.0)).abs() * x.COST
    out = []
    for c in w.columns:
        sign = np.sign(w[c].values)
        start = None
        for i in range(len(sign) + 1):
            s = sign[i] if i < len(sign) else 0
            prev = sign[i - 1] if i > 0 else 0
            if s != prev:
                if prev != 0 and start is not None:
                    a, z = w.index[start], w.index[i] if i < len(sign) else w.index[-1]
                    seg = slice(w.index[start + 1] if start + 1 < len(w) else a, z)
                    pnl = float(contrib[c][seg].sum() - cost[c].loc[a] - (cost[c].loc[z] if i < len(sign) else 0))
                    out.append((c, 'LONG' if prev > 0 else 'SHORT', a, z, pnl))
                start = i if s != 0 else None
    return pd.DataFrame(out, columns=['coin', 'side', 'entry', 'exit', 'pnl'])


def stats(r, a, z, trades):
    r = r[(r.index >= a) & (r.index < z)]
    eq = DEPOSIT * (1 + r.cumsum())
    dd = float(((eq.cummax() - eq) / eq.cummax()).max() * 100)
    yrs = len(r) / 365
    ann = float(r.sum() * 100 / yrs)
    m = r.resample('ME').sum() * 100
    tr = trades[(trades.exit >= a) & (trades.exit < z)]
    return {
        'annual_return_pct': round(ann, 1), 'max_drawdown_pct': round(dd, 1), 'ratio': round(ann / dd, 2),
        'sharpe': round(float(r.mean() / r.std() * np.sqrt(365)), 2),
        'months_positive_pct': int(round((m > 0).mean() * 100)), 'worst_month_pct': round(float(m.min()), 1),
        'trades': int(len(tr)), 'trades_per_month': round(len(tr) / (yrs * 12), 1),
        'win_rate_pct': round(float((tr.pnl > 0).mean() * 100), 1) if len(tr) else 0.0,
    }, m


def build():
    x.COINS = LIVE_COINS
    px, fu = x.load()
    px = px[px.index <= x.END]
    fu = fu.reindex(px.index).fillna(0.0)
    w = x.weights(x.signal('MOM28', px, fu), px)
    r, _ = x.pnl(w, px, fu)
    start = w.index[(w.abs().sum(axis=1) > 0).values.argmax()]  # первая собранная корзина
    r = r[r.index > start]
    trades = legs(w, px, fu)
    trades = trades[trades.exit > start]
    end = r.index[-1] + pd.Timedelta('1D')
    eq = DEPOSIT * (1 + r.cumsum())
    dd = (eq.cummax() - eq) / eq.cummax() * 100
    years = len(r) / 365
    total = float(r.sum() * 100)

    def pct_between(a, z):
        return round(float(r[(r.index >= pd.Timestamp(a)) & (r.index < pd.Timestamp(z))].sum() * 100), 1)

    days = (trades.exit - trades.entry).dt.total_seconds() / 86400
    train, _ = stats(r, start, x.SPLIT, trades)
    hold, _ = stats(r, x.SPLIT, end, trades)
    full, mret = stats(r, start, end, trades)
    monthly = pd.DataFrame({'equity': eq, 'dd': dd}).resample('ME').last()
    out = {
        'params': {
            'symbols': [f'{c}USDT' for c in LIVE_COINS], 'side': 'NEUTRAL', 'timeframe': '1D',
            'signal': {'type': 'momentum', 'lookback_days': 28}, 'rebalance_days': 7, 'top_pct': 20,
            'min_per_side': 3, 'min_history_days': 90, 'deposit': DEPOSIT, 'gross_usdt': DEPOSIT,
            'costs_pct_of_turnover': x.COST * 100,
        },
        'period': {'start': str(start.date()), 'end': str(r.index[-1].date())},
        'metrics': {
            'total_return_pct': round(total, 1),
            'avg_annual_return_pct': round(total / years, 1),
            'max_drawdown_pct': round(float(dd.max()), 1),
            'trades': int(len(trades)),
            'win_rate_pct': round(float((trades.pnl > 0).mean() * 100), 1),
            'stops': 0,
            'full_grid_fills': int(len(trades)),
            'avg_trade_hours': round(float(days.mean() * 24), 1),
            'max_trade_days': round(float(days.max()), 1),
            'liquidations': 0,
            'period_2021_2023_pct': pct_between('2021-01-01', '2024-01-01'),
            'period_2024_2026_pct': pct_between('2024-01-01', '2027-01-01'),
            'train': train, 'holdout': hold,
        },
        'yearly': [{'year': int(y), 'return_pct': pct_between(f'{y}-01-01', f'{y + 1}-01-01')}
                   for y in range(r.index[0].year, r.index[-1].year + 1)],
        'equity_curve': [{'date': str(i.date()), 'equity': round(float(v.equity), 2),
                          'drawdown_pct': round(float(v.dd), 1)} for i, v in monthly.iterrows()],
    }
    q = mret.rolling(3).sum().dropna()
    expect = {
        **{k: full[k] for k in ('annual_return_pct', 'max_drawdown_pct', 'worst_month_pct',
                                'months_positive_pct', 'trades_per_month', 'win_rate_pct')},
        'sharpe': full['sharpe'],
        'month_p5_pct': round(float(mret.quantile(0.05)), 1),
        'month_median_pct': round(float(mret.median()), 1),
        'month_p95_pct': round(float(mret.quantile(0.95)), 1),
        'three_months_normal_pct': [round(float(q.quantile(0.05)), 1), round(float(q.quantile(0.95)), 1)],
        'worst_three_months_history_pct': round(float(q.min()), 1),
        'avg_trade_days': round(float(days.mean()), 1),
    }
    return out, expect


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    out, expect = build()
    Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=1))
    print(json.dumps({'metrics': out['metrics'], 'yearly': out['yearly'], 'period': out['period'], 'expect': expect},
                     ensure_ascii=False, indent=1))
