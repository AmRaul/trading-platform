"""Гипотеза: Donchian 20, ОДИН вход, стоп 1.5 ATR, размер из риска 1%, без доборов — три вида трейлинга.
Критерии записаны ДО прогона (2026-11-29). Три варианта = три попытки одной идеи.

Стоп 1.5 ATR и порог +2 ATR выведены из разбора входов (entry_quality.py) на ОБУЧАЮЩЕМ периоде,
поэтому обучающий — только проверка на здравость, решает отложенный (открывается один раз).

Общее (6 монет BTC ETH SOL AVAX LINK XRP, капитал $6000, без реинвестирования):
  вход — close 1h > max high 20 закрытых дневок, по open следующего часа (как у базы);
  ATR — ATR14 дневок в % на момент входа, фиксируется на сделку;
  начальный стоп — вход − 1.5 ATR; размер — $60 (1% капитала) / (1.5 ATR), не больше $3000 на монету;
  стоп исполняется по min(open, стоп) − 0.05%; комиссия 0.055%, funding 0.01%/8ч с лонга.
Трейлинг:
  T1_CHANDELIER — после хода +2 ATR от входа стоп = max(стоп, максимум с входа − 3 ATR), каждый час;
  T2_CHANNEL    — выход по close 1h < min low 10 закрытых дневок (как база) или по начальному стопу;
  T3_EMA20      — выход по close 1h < EMA20 последней закрытой дневки или по начальному стопу.
База — Donchian 20/10, $1000 фикс., без стопа (бумажный тест).

Обучающий (2021-01 → 2024-07), здравость: Sharpe ≥ 0.9 × Sharpe базы. Только прошедшие — на отложенный.
Отложенный (2024-07 → 2026-10), один раз, вариант подтверждён, если ЛЮБОЕ:
  «замена»     — Sharpe ≥ Sharpe базы и просадка в единицах волатильности ≤ базы;
  «добавление» — дневная корреляция с базой ≤ 0.6 и Sharpe портфеля (база + вариант, равный риск) > базы.
"""
import argparse
import json

import numpy as np
import pandas as pd

import hypothesis_runner as hr
import long_trend_classic as lt

CAPITAL, RISK, STOP_ATR, TRAIL_ON, TRAIL_ATR, MAX_NOTIONAL = 6000.0, 0.01, 1.5, 2.0, 3.0, 3000.0
FEE, SLIP, FUND_1H = lt.FEE, lt.SLIP, lt.FUND_1H


def prep(h1):
    d = lt.ohlc(h1.reset_index(), "1D")
    tr = np.maximum(d.high - d.low, np.maximum(abs(d.high - d.close.shift()), abs(d.low - d.close.shift())))
    return {"hi20": lt.to_1h(d.high.rolling(20).max(), "1D", h1),
            "lo10": lt.to_1h(d.low.rolling(10).min(), "1D", h1),
            "ema20": lt.to_1h(lt.ema(d.close, 20), "1D", h1),
            "atr": lt.to_1h((tr / d.close).rolling(14).mean(), "1D", h1)}


def simulate(h1, p, mode):
    o, h, l, c = (h1[k].values for k in ("open", "high", "low", "close"))
    n = len(h1)
    entry = c > p["hi20"]
    cash, u, eq, trades = 0.0, 0.0, np.zeros(n), []
    for i in range(1, n):
        if u == 0 and entry[i - 1] and not np.isnan(p["atr"][i - 1]):
            atr = p["atr"][i - 1]
            notional = min(CAPITAL * RISK / (STOP_ATR * atr), MAX_NOTIONAL)
            ep, u = o[i], notional / o[i]
            stop, top, t_in, armed = ep * (1 - STOP_ATR * atr), h[i], h1.index[i], False
            cash -= u * ep + u * ep * FEE
            cash_in = cash + u * ep + u * ep * FEE
            risk_usd = u * ep * STOP_ATR * atr
        if u:
            px = None
            if mode == "T2_CHANNEL" and c[i - 1] < p["lo10"][i - 1] and h1.index[i] > t_in:
                px = o[i]
            elif mode == "T3_EMA20" and c[i - 1] < p["ema20"][i - 1] and h1.index[i] > t_in:
                px = o[i]
            elif l[i] <= stop:
                px = min(o[i], stop) * (1 - SLIP)
            if px is not None:
                cash += u * px - u * px * FEE
                pnl = cash - cash_in
                trades.append({"entry": t_in, "exit": h1.index[i], "pnl": pnl, "r": pnl / risk_usd, "orders": 1})
                u = 0.0
            else:
                cash -= u * c[i] * FUND_1H
                top = max(top, h[i])
                if mode == "T1_CHANDELIER":
                    if not armed and top >= ep * (1 + TRAIL_ON * atr):
                        armed = True
                    if armed:
                        stop = max(stop, top - TRAIL_ATR * atr * ep)
        eq[i] = cash + u * c[i]
    return pd.Series(eq, index=h1.index + pd.Timedelta("1h")), pd.DataFrame(trades)


def trade_stats(tr, a, b):
    t = tr[(tr["exit"] >= a) & (tr["exit"] < b)] if len(tr) else tr
    if not len(t):
        return {}
    return {"trades": int(len(t)), "win_pct": round(float((t["pnl"] > 0).mean() * 100), 1),
            "avg_r": round(float(t["r"].mean()), 2), "median_r": round(float(t["r"].median()), 2),
            "r_ge_5_pct": round(float((t["r"] >= 5).mean() * 100), 1), "best_r": round(float(t["r"].max()), 1),
            "avg_days": round(float(((t["exit"] - t["entry"]).dt.total_seconds() / 86400).mean()), 1)}


if __name__ == "__main__":
    # сравнение с базой — только при прогоне гипотезы; карточке (donchian_ema_card.py) нужны prep/simulate
    import stage1_donchian_gold as s1

    ap = argparse.ArgumentParser()
    ap.add_argument("--reveal", action="store_true")
    args = ap.parse_args()
    periods = {"train": (hr.START, hr.SPLIT)}
    if args.reveal:
        periods["holdout"] = (hr.SPLIT, hr.END)

    data = {c: lt.load(c) for c in lt.COINS}
    prepped = {c: prep(h) for c, h in data.items()}
    base_runs = [s1.simulate(h, *s1.donchian_signals(h, 1))[0] for h in data.values()]
    base = s1.portfolio_daily(base_runs)
    res = {"BASE": {p: s1.m(s1.cut(base, a, b)) for p, (a, b) in periods.items()}}
    print("BASE", json.dumps(res["BASE"]), flush=True)

    for mode in ("T1_CHANDELIER", "T2_CHANNEL", "T3_EMA20"):
        runs = {c: simulate(data[c], prepped[c], mode) for c in data}
        x = s1.portfolio_daily([r[0] for r in runs.values()])
        tr = pd.concat([r[1] for r in runs.values() if len(r[1])], ignore_index=True)
        k, cm = s1.combo_metrics(base, x[x.index >= hr.START], periods)
        r = {p: {**s1.m(s1.cut(x, a, b)), **cm[p], **trade_stats(tr, a, b)} for p, (a, b) in periods.items()}
        r["passes_train"] = r["train"]["sharpe"] >= 0.9 * res["BASE"]["train"]["sharpe"]
        if args.reveal:
            if not r["passes_train"]:
                r.pop("holdout", None)
            else:
                h, bh = r["holdout"], res["BASE"]["holdout"]
                r["replace"] = h["sharpe"] >= bh["sharpe"] and h["dd_in_vol"] <= bh["dd_in_vol"]
                r["add"] = h["corr"] <= 0.6 and h["sharpe_combo"] > h["sharpe_base"]
                r["confirmed"] = r["replace"] or r["add"]
        res[mode] = r
        print(mode, json.dumps(r, default=str), flush=True)
