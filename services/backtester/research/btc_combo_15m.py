"""
Поиск связки для пирамидинга на BTC, семейство 2 (18.12.2026): триггер на 15m,
фильтр на старшем ТФ. Исполнение на 15m свечах, остальное как в btc_combo_search.py.

  фильтр  — none | ema200d | ema4h (EMA50>EMA200 и close>EMA200) | mrc4h (close 4h по нужную
            сторону средней MRC 4h)
  триггер — st15 (разворот Supertrend 10/3 на 15m) | mrc_rev_15m (возврат в канал от внутренней
            полосы MRC 15m) | mrc_brk_15m (пробой внутренней полосы MRC 15m) | dc20_15m (пробой
            Donchian 20 на 15m) | emax_1h (пересечение EMA20/50 на 1h)
  выход   — trail | mrc_mean1h (1h по ту сторону средней MRC 1h) | ema20_4h (4h по ту сторону EMA20)
  k       — 0.25 / 0.5 / 1.0 / 1.5 × U (медианный дневной диапазон BTC до SPLIT), ордеров 1 / 3 / 4.

КРИТЕРИЙ (записан до прогона, тот же, что у семейства 1):
  отбор только на обучающем (до 2024-07-01), сделок ≥ 30, только пирамиды (3/4 ордера);
  устойчивость: медиана ratio соседей по k ≥ 0.6 × ratio варианта;
  пирамида лучше своего же одного ордера — только для выходов по сигналу (у бота при 1 ордере
  нет трейлинга, поэтому для выхода trail контроль одним ордером некорректен);
  ratio на обучающем ≥ 0.8;
  прошедшие (не больше 3 разных связок) открываются на отложенном один раз:
  подтверждение — ratio ≥ 0.5 и доходность > 0.
"""
import argparse
import itertools
import json
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd

import btc_combo_search as b
import donchian_pyramid as dp
from mrc_supertrend_pyramid import supertrend_dir

b.TFD['15m'] = pd.Timedelta('15min')
RULE = {'15m': '15min', '1h': '1h', '4h': '4h', '1d': '1D'}
FUNDING_15M = 0.0001 / 32

REGIMES = ['none', 'ema200d', 'ema4h', 'mrc4h']
TRIGGERS = ['st15', 'mrc_rev_15m', 'mrc_brk_15m', 'dc20_15m', 'emax_1h']
EXITS = ['trail', 'mrc_mean1h', 'ema20_4h']
KS = [0.25, 0.5, 1.0, 1.5]
OCS = [1, 3, 4]
SIDES = ['LONG', 'SHORT']


def frame(tf):
    if tf not in b.FRAMES:
        x = b.DF.resample(RULE[tf], on='timestamp').agg(
            {'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last'}).dropna()
        x['avail'] = x.index + b.TFD[tf]
        b.FRAMES[tf] = x
    return b.FRAMES[tf]


b.frame = frame


def regime(name, s):
    if name != 'mrc4h':
        return b.regime(name, s)
    x, m = frame('4h'), b.mrc('4h')
    cond = s * (x['close'] - m['meanline']) > 0
    cond.iloc[:400] = False
    return b.state('4h', cond)


def trigger(name, s):
    if name == 'st15':
        x = frame('15m')
        d = pd.Series(supertrend_dir(x), index=x.index)
        cond = (d == s) & (d.shift(1) == -s)
        return b.event('15m', cond)
    if name == 'emax_1h':
        x = frame('1h')
        dd = x['close'].ewm(span=20, adjust=False).mean() - x['close'].ewm(span=50, adjust=False).mean()
        return b.event('1h', (s * dd > 0) & (s * dd.shift(1) <= 0))
    if name == 'dc20_15m':
        x = frame('15m')
        if s > 0:
            return b.event('15m', x['close'] > x['high'].rolling(20).max().shift(1))
        return b.event('15m', x['close'] < x['low'].rolling(20).min().shift(1))
    x, m = frame('15m'), b.mrc('15m')
    c, pc = x['close'], x['close'].shift(1)
    if name == 'mrc_rev_15m':
        band = m['loband1'] if s > 0 else m['upband1']
        cond = (s * (pc - band.shift(1)) < 0) & (s * (c - band) > 0)
    else:
        band = m['upband1'] if s > 0 else m['loband1']
        cond = (s * (pc - band.shift(1)) <= 0) & (s * (c - band) > 0)
    cond.iloc[:400] = False
    return b.event('15m', cond)


def exit_signal(name, s):
    if name == 'trail':
        return None
    if name == 'mrc_mean1h':
        x, m = frame('1h'), b.mrc('1h')
        return b.event('1h', s * (x['close'] - m['meanline']) < 0)
    x = frame('4h')
    return b.event('4h', s * (x['close'] - x['close'].ewm(span=20, adjust=False).mean()) < 0)


def init():
    df = pd.read_csv(dp.DATA / 'BTCUSDT_15m_binance_futures.csv', parse_dates=['timestamp'])
    b.DF = df.sort_values('timestamp').drop_duplicates('timestamp').reset_index(drop=True)
    b.BAR_CLOSE = b.DF['timestamp'] + pd.Timedelta('15min')


def run(task):
    side, reg, trg, ext = task
    s = 1 if side == 'LONG' else -1
    sig = regime(reg, s) & trigger(trg, s)
    xs = exit_signal(ext, s)
    u0 = dp.vol_unit(b.DF)
    end = b.DF['timestamp'].iloc[-1] + pd.Timedelta('15min')
    out = []
    for k, oc in itertools.product(KS, OCS):
        cfg = dp.bot_config(round(k * u0, 2), oc, False, None)
        realized, floating, trades = dp.simulate(b.DF, sig, cfg, side=side,
                                                 funding_per_bar=FUNDING_15M, exit_sig=xs)
        out.append({'side': side, 'regime': reg, 'entry': trg, 'exit': ext, 'k': k, 'oc': oc,
                    'u': round(k * u0, 2),
                    'is': dp.period_stats(b.DF, realized, floating, trades, b.DF['timestamp'].iloc[0], dp.SPLIT),
                    'oos': dp.period_stats(b.DF, realized, floating, trades, dp.SPLIT, end)})
    return out


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    args = ap.parse_args()
    tasks = list(itertools.product(SIDES, REGIMES, TRIGGERS, EXITS))
    with Pool(initializer=init) as pool:
        res = [r for rs in pool.map(run, tasks) for r in rs]
    out = Path(args.out)
    (out / 'btc15_train.json').write_text(json.dumps(
        [{k: v for k, v in r.items() if k != 'oos'} for r in res], ensure_ascii=False, default=str))
    (out / 'btc15_holdout.json').write_text(json.dumps(
        [{k: v for k, v in r.items() if k != 'is'} for r in res], ensure_ascii=False, default=str))
    print(f'{len(res)} прогонов')
