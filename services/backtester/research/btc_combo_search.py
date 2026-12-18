"""
Поиск связки индикаторов для пирамидинга на BTC (18.12.2026).

Компоненты (лонг; шорт — зеркально):
  режим   — none | ema200d (дневка выше EMA200) | ema4h (4h EMA50>EMA200 и close>EMA200)
  вход    — пробой Donchian (20/55 на 4h, 20 на 1d), возврат в канал MRC от нижней внутренней
            полосы (1h/4h), пробой верхней внутренней полосы MRC 4h, пересечение EMA20/50 4h
  выход   — trail (только трейлинг/стоп бота) | ema20d (дневка ниже EMA20) |
            dc10d (дневка ниже минимума 10 дней) | mrc_mean4h (4h ниже средней MRC)
  пирамида — order_count 1 (один вход — контроль) / 3 / 4, шаг = стоп = трейлинг = k×U,
            U — медианный дневной диапазон BTC до SPLIT.
Сопровождение — PositionCalculator живого бота (donchian_pyramid.simulate), 1h свечи,
комиссия 0.055%, funding 0.01%/8ч, первый ордер 25% депозита (4 ордера = 1:1).

КРИТЕРИЙ (записан до прогона):
  отбор только на обучающем (до 2024-07-01), сделок ≥ 30;
  победитель = лучший ratio (годовая доходность / макс. просадка) среди пирамид (order_count 3/4);
  устойчивость: медиана ratio соседей по k (тот же комбо, k±шаг) ≥ 0.6 × победителя;
  пирамида должна быть лучше своего же order_count=1 по ratio на обучающем;
  подтверждение: на отложенном ratio ≥ 0.5 и доходность > 0 — открывается один раз
  для топ-3 разных связок (режим+вход+выход).
Отложенный период пишется в отдельный файл и не печатается до решения по обучающему.

Запуск:
  docker run --rm -v "$PWD":/w:ro -v /backend:… (см. README) research/btc_combo_search.py --out /out
"""
import argparse
import itertools
import json
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd

import donchian_pyramid as dp
from indicators import TechnicalIndicators

TI = TechnicalIndicators()
TFD = {'1h': pd.Timedelta('1h'), '4h': pd.Timedelta('4h'), '1d': pd.Timedelta('1D')}

REGIMES = ['none', 'ema200d', 'ema4h']
ENTRIES = ['dc20_4h', 'dc55_4h', 'dc20_1d', 'mrc_rev_1h', 'mrc_rev_4h', 'mrc_brk_4h', 'emax_4h']
EXITS = ['trail', 'ema20d', 'dc10d', 'mrc_mean4h']
KS = [0.5, 1.0, 1.5, 2.0, 3.0]
OCS = [1, 3, 4]
SIDES = ['LONG', 'SHORT']

DF = None
BAR_CLOSE = None
FRAMES = {}


def frame(tf):
    if tf not in FRAMES:
        rule = {'1h': '1h', '4h': '4h', '1d': '1D'}[tf]
        x = DF.resample(rule, on='timestamp').agg(
            {'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last'}).dropna()
        x['avail'] = x.index + TFD[tf]
        FRAMES[tf] = x
    return FRAMES[tf]


def state(tf, cond):
    """Условие по закрытой свече tf → значение на закрытии каждого 1h бара."""
    x = frame(tf)
    m = pd.merge_asof(pd.DataFrame({'t': BAR_CLOSE}),
                      pd.DataFrame({'t': x['avail'].values, 'v': cond.values.astype(float)}), on='t')
    return (m['v'].fillna(0).values > 0.5)


def event(tf, cond):
    """Событие на закрытии свечи tf → True на 1h баре, закрывающемся в тот же момент."""
    x = frame(tf)
    times = set(x['avail'][cond.fillna(False).values])
    return BAR_CLOSE.isin(times).values


def mrc(tf):
    x = frame(tf)
    return TI.calculate_mrc(x, length=200)


def regime(name, s):
    if name == 'none':
        return np.ones(len(DF), dtype=bool)
    if name == 'ema200d':
        x = frame('1d')
        e = x['close'].ewm(span=200, adjust=False).mean()
        cond = (s * (x['close'] - e) > 0)
        cond.iloc[:200] = False
        return state('1d', cond)
    x = frame('4h')
    e50 = x['close'].ewm(span=50, adjust=False).mean()
    e200 = x['close'].ewm(span=200, adjust=False).mean()
    cond = (s * (e50 - e200) > 0) & (s * (x['close'] - e200) > 0)
    cond.iloc[:200] = False
    return state('4h', cond)


def entry(name, s):
    if name.startswith('dc'):
        n, tf = int(name[2:4]), name[-2:]
        x = frame(tf)
        if s > 0:
            cond = x['close'] > x['high'].rolling(n).max().shift(1)
        else:
            cond = x['close'] < x['low'].rolling(n).min().shift(1)
        return event(tf, cond)
    if name.startswith('mrc'):
        tf = name[-2:]
        x, m = frame(tf), mrc(tf)
        c, pc = x['close'], x['close'].shift(1)
        if name.startswith('mrc_rev'):
            band = m['loband1'] if s > 0 else m['upband1']
            cond = (s * (pc - band.shift(1)) < 0) & (s * (c - band) > 0)
        else:
            band = m['upband1'] if s > 0 else m['loband1']
            cond = (s * (pc - band.shift(1)) <= 0) & (s * (c - band) > 0)
        cond.iloc[:400] = False
        return event(tf, cond)
    x = frame('4h')
    d = x['close'].ewm(span=20, adjust=False).mean() - x['close'].ewm(span=50, adjust=False).mean()
    cond = (s * d > 0) & (s * d.shift(1) <= 0)
    cond.iloc[:50] = False
    return event('4h', cond)


def exit_signal(name, s):
    if name == 'trail':
        return None
    if name == 'ema20d':
        x = frame('1d')
        return event('1d', s * (x['close'] - x['close'].ewm(span=20, adjust=False).mean()) < 0)
    if name == 'dc10d':
        x = frame('1d')
        if s > 0:
            return event('1d', x['close'] < x['low'].rolling(10).min().shift(1))
        return event('1d', x['close'] > x['high'].rolling(10).max().shift(1))
    x, m = frame('4h'), mrc('4h')
    return event('4h', s * (x['close'] - m['meanline']) < 0)


def init():
    global DF, BAR_CLOSE
    DF = dp.load_1h('BTC')
    BAR_CLOSE = DF['timestamp'] + pd.Timedelta('1h')


def run(task):
    side, reg, ent, ext = task
    s = 1 if side == 'LONG' else -1
    sig = regime(reg, s) & entry(ent, s)
    xs = exit_signal(ext, s)
    u0 = dp.vol_unit(DF)
    end = DF['timestamp'].iloc[-1] + pd.Timedelta('1h')
    out = []
    for k, oc in itertools.product(KS, OCS):
        cfg = dp.bot_config(round(k * u0, 2), oc, False, None)
        realized, floating, trades = dp.simulate(DF, sig, cfg, side=side, exit_sig=xs)
        out.append({'side': side, 'regime': reg, 'entry': ent, 'exit': ext, 'k': k, 'oc': oc,
                    'u': round(k * u0, 2),
                    'is': dp.period_stats(DF, realized, floating, trades, DF['timestamp'].iloc[0], dp.SPLIT),
                    'oos': dp.period_stats(DF, realized, floating, trades, dp.SPLIT, end)})
    return out


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    args = ap.parse_args()
    tasks = list(itertools.product(SIDES, REGIMES, ENTRIES, EXITS))
    with Pool(initializer=init) as pool:
        res = [r for rs in pool.map(run, tasks) for r in rs]
    out = Path(args.out)
    holdout = [{**{k: v for k, v in r.items() if k != 'is'}} for r in res]
    train = [{k: v for k, v in r.items() if k != 'oos'} for r in res]
    (out / 'btc_combo_train.json').write_text(json.dumps(train, ensure_ascii=False, default=str))
    (out / 'btc_combo_holdout.json').write_text(json.dumps(holdout, ensure_ascii=False, default=str))
    print(f'{len(res)} прогонов')
