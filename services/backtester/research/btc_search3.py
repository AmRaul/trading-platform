"""
BTC: пирамиды и точечный вход (18.12.2026), с проверкой на свежих данных.

Связки — те же компоненты, что в btc_combo_search.py (семейство 1h) и btc_combo_15m.py
(семейство 15m): режим × вход × выход, лонг и шорт.

Виды:
  pyramid — живой бот (PositionCalculator), k = 0.25..3 × U, 3 или 4 ордера;
  single  — один ордер на весь депозит, стоп sl×U от входа, трейлинг tr×U от лучшей цены
            (tr = 0 — без трейлинга, тогда выход только по стопу или сигналу).
U — медианный дневной диапазон BTC на обучающем периоде (фьючерсы, до 2024-07), одно число
на все наборы данных.

Данные:
  train — фьючерсы Binance 2021-01 → 2024-07 (отбор);
  fresh — спот Binance BTCUSDT 2017-08 → 2020-12 (ни разу не использовался; первые 200 дней —
          прогрев индикаторов, статистика с 2018-03-06);
  late  — фьючерсы 2024-07 → 2026-11 (часть связок уже открыта — только для справки).

КРИТЕРИЙ (записан до прогона):
  кандидат: на train сделок ≥ 30, ratio (годовая доходность / макс. просадка) ≥ 0.8,
  устойчивость — медиана ratio соседей по главному расстоянию (k у пирамиды, sl у точечного
  входа при том же трейлинге) ≥ 0.6 × ratio кандидата;
  на fresh открываются до 5 лучших разных связок каждого вида (pyramid / single);
  подтверждение: на fresh ratio ≥ 0.5 и доходность > 0, сделок ≥ 15.
  Подтверждённые — кандидаты в бумажный тест (новым бэктестом не дополнять).
"""
import argparse
import itertools
import json
from multiprocessing import Pool
from pathlib import Path

import numpy as np
import pandas as pd

import btc_combo_search as b
import btc_combo_15m as m
import donchian_pyramid as dp

FRESH_CSV = '/out/BTCUSDT_15m_spot_2017_2020.csv'
FRESH_START = pd.Timestamp('2018-03-06')
FUT_START = pd.Timestamp('2021-01-01')

FAM = {
    '1h': (b.REGIMES, b.ENTRIES, b.EXITS, '1h'),
    '15m': (m.REGIMES, m.TRIGGERS, m.EXITS, '15min'),
}
PYR_KS = [0.25, 0.5, 1.0, 1.5, 2.0, 3.0]
OCS = [3, 4]
SLS = [0.5, 1.0, 1.5, 2.0, 3.0]
TRS = [0, 1.0, 2.0, 3.0]
DEPOSIT = dp.DEPOSIT
U0 = None


def load(path, bar):
    df = pd.read_csv(path)
    df['timestamp'] = pd.to_datetime(df['timestamp'], format='mixed')
    df = df.sort_values('timestamp').drop_duplicates('timestamp').reset_index(drop=True)
    if bar == '1h':
        df = df.resample('1h', on='timestamp').agg(
            {'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last', 'volume': 'sum'}).dropna().reset_index()
    return df


def set_data(df, bar):
    b.DF = df
    b.FRAMES.clear()
    b.BAR_CLOSE = df['timestamp'] + pd.Timedelta(bar)


def signals(fam, side, reg, ent, ext):
    s = 1 if side == 'LONG' else -1
    if fam == '1h':
        return b.regime(reg, s) & b.entry(ent, s), b.exit_signal(ext, s)
    return m.regime(reg, s) & m.trigger(ent, s), m.exit_signal(ext, s)


def sim_single(df, sig, sl, tr, side, exit_sig, funding_per_bar):
    s = 1 if side == 'LONG' else -1
    o, h, l, c = (df[k].values for k in ('open', 'high', 'low', 'close'))
    ts = df['timestamp'].values
    n = len(df)
    realized, floating = np.zeros(n), np.zeros(n)
    trades, cum, i = [], 0.0, 0
    size = DEPOSIT
    while i < n:
        realized[i] = cum
        if not sig[i]:
            i += 1
            continue
        entry = c[i]
        stop = entry * (1 - s * sl / 100)
        best = entry
        fees, funding, reason = size * dp.FEE, 0.0, None
        j = i + 1
        while j < n and reason is None:
            funding += s * size * funding_per_bar
            path = [o[j], l[j], h[j], c[j]] if c[j] >= o[j] else [o[j], h[j], l[j], c[j]]
            for idx, p in enumerate(path):
                if s * (p - stop) <= 0:
                    exit_price = p if idx == 0 else stop * (1 - s * dp.SL_SLIPPAGE)
                    reason = 'stop'
                    break
                if s * (p - best) > 0:
                    best = p
                    if tr:
                        new = best * (1 - s * tr / 100)
                        if s * (new - stop) > 0:
                            stop = new
            if reason is None and exit_sig is not None and exit_sig[j]:
                exit_price, reason = c[j], 'signal'
            if reason is None:
                floating[j] = s * size * (c[j] - entry) / entry - fees - funding
            else:
                fees += size * (exit_price / entry) * dp.FEE
                pnl = s * size * (exit_price - entry) / entry - fees - funding
                cum += pnl
                trades.append((pd.Timestamp(ts[i]), pd.Timestamp(ts[j]), 1, reason, pnl))
            realized[j] = cum
            j += 1
        i = j
    return realized, floating, trades


def stats(df, r, f, t, start, end):
    st = dp.period_stats(df, r, f, t, start, end)
    if st:
        st['win'] = float(st['win'])
    return st


def variants(kind, ext):
    if kind == 'pyramid':
        return [(k, oc) for k in PYR_KS for oc in OCS]
    return [(sl, tr) for sl in SLS for tr in TRS if not (tr == 0 and ext == 'trail')]


def run(task):
    fam, kind, side, reg, ent, ext = task
    bar = FAM[fam][3]
    fund = dp.FUNDING_PER_BAR if fam == '1h' else 0.0001 / 32
    out = {v: {} for v in variants(kind, ext)}
    for dname, path in (('fut', dp.DATA / 'BTCUSDT_15m_binance_futures.csv'), ('fresh', FRESH_CSV)):
        df = load(path, '1h' if fam == '1h' else '15m')
        set_data(df, bar)
        sig, xs = signals(fam, side, reg, ent, ext)
        end = df['timestamp'].iloc[-1] + pd.Timedelta(bar)
        for v in out:
            if kind == 'pyramid':
                cfg = dp.bot_config(round(v[0] * U0, 2), v[1], False, None)
                r, f, t = dp.simulate(df, sig, cfg, side=side, funding_per_bar=fund, exit_sig=xs)
            else:
                r, f, t = sim_single(df, sig, v[0] * U0, v[1] * U0, side, xs, fund)
            if dname == 'fut':
                out[v]['train'] = stats(df, r, f, t, FUT_START, dp.SPLIT)
                out[v]['late'] = stats(df, r, f, t, dp.SPLIT, end)
            else:
                out[v]['fresh'] = stats(df, r, f, t, FRESH_START, end)
    return [{'fam': fam, 'kind': kind, 'side': side, 'regime': reg, 'entry': ent, 'exit': ext,
             'a': v[0], 'b': v[1], **res} for v, res in out.items()]


def init(u0):
    global U0
    U0 = u0


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    args = ap.parse_args()
    u0 = dp.vol_unit(load(dp.DATA / 'BTCUSDT_15m_binance_futures.csv', '1h'))
    tasks = [(fam, kind, side, reg, ent, ext)
             for fam, (regs, ents, exts, _) in FAM.items()
             for kind in ('pyramid', 'single')
             for side, reg, ent, ext in itertools.product(['LONG', 'SHORT'], regs, ents, exts)]
    with Pool(initializer=init, initargs=(u0,)) as pool:
        res = [r for rs in pool.map(run, tasks, chunksize=1) for r in rs]
    out = Path(args.out)
    for part in ('train', 'fresh', 'late'):
        keep = {'train', 'fresh', 'late'} - {part}
        (out / f'btc3_{part}.json').write_text(json.dumps(
            [{k: v for k, v in r.items() if k not in keep} for r in res], ensure_ascii=False, default=str))
    print(f'U={u0:.2f}%  {len(res)} прогонов')
