"""
Рыночно-нейтральный портфель между монетами (18.12.2026).

Вселенная: ликвидные USDT-M перпетуалы Binance (данные в data/), без мемкоинов 1000PEPE и WIF.
Монета участвует, если у неё ≥ 90 дней истории и есть свеча в день ребалансировки.
Раз в 7 дней (на закрытии дня UTC) монеты ранжируются по сигналу; лонг — верхние 20%, шорт —
нижние 20% (не меньше 3 с каждой стороны), равные доли, 0.5 депозита в лонге и 0.5 в шорте.
PnL — дневные close-to-close доходности, funding по факту (лонг платит положительный),
издержки 0.075% от оборота на ребалансировке (комиссия taker 0.055% + проскальзывание 0.02%).

Сигналы (6 вариантов, больше не добавлять — см. Bailey & López de Prado):
  MOM28   — доходность за 28 дней (лонг сильных);
  MOM56   — доходность за 56 дней;
  REV7    — минус доходность за 7 дней (лонг проигравших недели);
  FUND7   — минус средний funding за 7 дней (лонг дешёвого фандинга, шорт дорогого);
  CTREND  — среднее z-оценок close / SMA(n), n = 5, 10, 20, 50, 100, 200 (упрощённый CTREND);
  COMBO   — средняя из пяти портфелей выше (без отбора).

КРИТЕРИЙ (записан до прогона):
  обучающий 2021-01 → 2024-07: Sharpe после издержек и funding ≥ 0.8 и Deflated Sharpe
  (N = 6 испытаний, с асимметрией и эксцессом) ≥ 0.95;
  прошедшие открываются на отложенном 2024-07 → 2026-10 один раз: Sharpe ≥ 0.5 и доходность > 0.
  Справочно (не критерий): корреляция дневного PnL с BTC.

Запуск (из services/backtester, PYTHONPATH=.:research):
    python research/xs_neutral.py --out <папка>
"""
import argparse
import json
import math
from pathlib import Path
from statistics import NormalDist

import numpy as np
import pandas as pd

DATA = Path(__file__).resolve().parent.parent / 'data'
COINS = ['BTC', 'ETH', 'SOL', 'XRP', 'BNB', 'DOGE', 'ADA', 'AVAX', 'LINK', 'LTC', 'BCH', 'TRX', 'XLM',
         'ATOM', 'UNI', 'NEAR', 'APT', 'ARB', 'OP', 'INJ', 'FET', 'SUI', 'TIA', 'TON', 'DYDX', 'XMR',
         'ZEC', 'HYPE']
START, SPLIT, END = pd.Timestamp('2021-01-01'), pd.Timestamp('2024-07-01'), pd.Timestamp('2026-10-02')
COST = 0.00075
REBAL_DAYS = 7
MIN_HISTORY = 90
SIGNALS = ['MOM28', 'MOM56', 'REV7', 'FUND7', 'CTREND']


def load():
    closes, funds = {}, {}
    for c in COINS:
        f = DATA / f'{c}USDT_15m_binance_futures.csv'
        if not f.exists():
            continue
        df = pd.read_csv(f, usecols=['timestamp', 'close'])
        df['timestamp'] = pd.to_datetime(df['timestamp'], format='mixed')
        closes[c] = df.set_index('timestamp')['close'].resample('1D').last()
        ff = DATA / f'{c}USDT_funding_binance.csv'
        if ff.exists():
            fd = pd.read_csv(ff)
            fd['timestamp'] = pd.to_datetime(fd['timestamp'], format='mixed')
            funds[c] = fd.set_index('timestamp')['rate'].resample('1D').sum()
    px = pd.DataFrame(closes).sort_index()
    fu = pd.DataFrame(funds).reindex(px.index).fillna(0.0).reindex(columns=px.columns, fill_value=0.0)
    return px, fu


def zscore_rows(x):
    return x.sub(x.mean(axis=1), axis=0).div(x.std(axis=1).replace(0, np.nan), axis=0)


def signal(name, px, fu):
    if name == 'MOM28':
        return px / px.shift(28) - 1
    if name == 'MOM56':
        return px / px.shift(56) - 1
    if name == 'REV7':
        return -(px / px.shift(7) - 1)
    if name == 'FUND7':
        return -fu.rolling(7).mean()
    parts = [zscore_rows(px / px.rolling(n).mean()) for n in (5, 10, 20, 50, 100, 200)]
    return sum(parts) / len(parts)


def weights(sig, px):
    """Веса на дни ребалансировки (держатся до следующей)."""
    hist = px.notna().cumsum()
    w = pd.DataFrame(0.0, index=px.index, columns=px.columns)
    days = px.index[(px.index >= START - pd.Timedelta(days=1))][::REBAL_DAYS]
    cur = pd.Series(0.0, index=px.columns)
    rebal = set(days)
    for d in px.index:
        if d in rebal:
            s = sig.loc[d]
            ok = s.notna() & px.loc[d].notna() & (hist.loc[d] >= MIN_HISTORY)
            s = s[ok]
            cur = pd.Series(0.0, index=px.columns)
            if len(s) >= 6:
                k = max(3, len(s) // 5)
                order = s.sort_values()
                cur[order.index[-k:]] = 0.5 / k
                cur[order.index[:k]] = -0.5 / k
        w.loc[d] = cur
    return w


def pnl(w, px, fu):
    ret = px.pct_change(fill_method=None).fillna(0.0)
    held = w.shift(1).fillna(0.0)  # вес с закрытия дня d действует на доходность дня d+1
    gross = (held * ret).sum(axis=1)
    funding = -(held * fu).sum(axis=1)
    turnover = (w - w.shift(1).fillna(0.0)).abs().sum(axis=1)
    return gross + funding - turnover * COST, turnover


def stats(r):
    r = r.dropna()
    eq = (1 + r).cumprod()
    dd = float((1 - eq / eq.cummax()).max() * 100)
    yrs = len(r) / 365
    ann = float((eq.iloc[-1] ** (1 / yrs) - 1) * 100)
    sh = float(r.mean() / r.std() * math.sqrt(365)) if r.std() > 0 else 0.0
    return {'ann': round(ann, 1), 'vol': round(float(r.std() * math.sqrt(365) * 100), 1), 'sharpe': round(sh, 2),
            'dd': round(dd, 1), 'ratio': round(ann / dd, 2) if dd > 0 else None,
            'skew': round(float(r.skew()), 2), 'kurt': round(float(r.kurt() + 3), 2), 'days': len(r)}


def deflated_sharpe(r, trial_sharpes_daily):
    """Bailey & López de Prado (2014): вероятность, что истинный Sharpe > ожидаемого максимума
    из N испытаний с нулевым краем. Sharpe — в дневных единицах."""
    nd = NormalDist()
    n = len(trial_sharpes_daily)
    v = float(np.var(trial_sharpes_daily, ddof=1))
    g = 0.5772156649
    sr0 = math.sqrt(v) * ((1 - g) * nd.inv_cdf(1 - 1 / n) + g * nd.inv_cdf(1 - 1 / (n * math.e)))
    sr = float(r.mean() / r.std())
    t = len(r)
    sk, ku = float(r.skew()), float(r.kurt() + 3)
    z = (sr - sr0) * math.sqrt(t - 1) / math.sqrt(1 - sk * sr + (ku - 1) / 4 * sr ** 2)
    return round(nd.cdf(z), 3)


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    px, fu = load()
    px = px[px.index <= END]
    fu = fu.reindex(px.index).fillna(0.0)
    daily = {}
    turn = {}
    for name in SIGNALS:
        w = weights(signal(name, px, fu), px)
        daily[name], turn[name] = pnl(w, px, fu)
    daily['COMBO'] = sum(daily[n] for n in SIGNALS) / len(SIGNALS)
    turn['COMBO'] = sum(turn[n] for n in SIGNALS) / len(SIGNALS)
    btc = px['BTC'].pct_change(fill_method=None)

    tr = {n: r[(r.index >= START) & (r.index < SPLIT)] for n, r in daily.items()}
    ho = {n: r[(r.index >= SPLIT) & (r.index < END)] for n, r in daily.items()}
    trial = [float(r.mean() / r.std()) for r in tr.values()]
    train_out, hold_out = {}, {}
    for n in daily:
        s = stats(tr[n])
        s['dsr'] = deflated_sharpe(tr[n], trial)
        s['turnover_per_year'] = round(float(turn[n][(turn[n].index >= START) & (turn[n].index < SPLIT)].sum() / 3.5), 1)
        s['corr_btc'] = round(float(tr[n].corr(btc.reindex(tr[n].index))), 2)
        s['years'] = {str(y): round(float(((1 + g).prod() - 1) * 100), 1) for y, g in tr[n].groupby(tr[n].index.year)}
        s['passes_train'] = bool(s['sharpe'] >= 0.8 and s['dsr'] >= 0.95)
        train_out[n] = s
        h = stats(ho[n])
        h['corr_btc'] = round(float(ho[n].corr(btc.reindex(ho[n].index))), 2)
        h['years'] = {str(y): round(float(((1 + g).prod() - 1) * 100), 1) for y, g in ho[n].groupby(ho[n].index.year)}
        hold_out[n] = h
    out = Path(a.out)
    (out / 'xs_train.json').write_text(json.dumps(train_out, ensure_ascii=False, indent=1))
    (out / 'xs_holdout.json').write_text(json.dumps(hold_out, ensure_ascii=False, indent=1))
    pd.DataFrame(daily).to_csv(out / 'xs_daily.csv')
    print(json.dumps(train_out, ensure_ascii=False, indent=1))
