"""JSON бэктеста для карточки «Лонг · Donchian 20 · один вход · стоп 1.5 ATR · выход EMA20 · 6 монет»
(backend/app/domain/ready_strategies/data/donchian_ema_6.json) — формат как у donchian_long_card.py,
расчёт — donchian_single_entry.simulate, вариант T3_EMA20. Плюс ожидания бумажного форвард-теста.

Запуск (из services/backtester, PYTHONPATH=.:research:../../backend):
    python research/donchian_ema_card.py --out ../../backend/app/domain/ready_strategies/data/donchian_ema_6.json
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

import donchian_single_entry as dse
import hypothesis_runner as hr
import long_trend_classic as lt

DEPOSIT = dse.CAPITAL


def build():
    runs = {}
    for c in lt.COINS:
        h1 = lt.load(c)
        runs[c] = dse.simulate(h1, dse.prep(h1), "T3_EMA20")
    eqs = [e[e.index >= hr.START] for e, _ in runs.values()]
    idx = eqs[0].index
    for e in eqs[1:]:
        idx = idx.union(e.index)
    pnl = sum(e.reindex(idx).ffill().fillna(0) for e in eqs)
    equity = DEPOSIT + pnl
    peak = np.maximum.accumulate(equity.values)
    dd = pd.Series((peak - equity.values) / peak * 100, index=idx)
    tr = pd.concat([t for _, t in runs.values() if len(t)], ignore_index=True)
    tr = tr[tr["exit"] >= hr.START]
    years = (idx[-1] - idx[0]).days / 365.25
    total = float(pnl.iloc[-1]) / DEPOSIT * 100

    def pct_between(a, b):
        s = pnl[(pnl.index >= pd.Timestamp(a)) & (pnl.index < pd.Timestamp(b))]
        if not len(s):
            return 0.0
        before = pnl[pnl.index < pd.Timestamp(a)]
        start = float(before.iloc[-1]) if len(before) else 0.0
        return round((float(s.iloc[-1]) - start) / DEPOSIT * 100, 1)

    monthly = pd.DataFrame({"equity": equity, "dd": dd}).resample("ME").last()
    m_ret = monthly["equity"].diff().fillna(monthly["equity"].iloc[0] - DEPOSIT) / DEPOSIT * 100
    q3 = (monthly["equity"].diff(3) / DEPOSIT * 100).dropna()
    hours = (tr["exit"] - tr["entry"]).dt.total_seconds() / 3600
    card = {
        "params": {
            "symbols": [f"{c}USDT" for c in lt.COINS], "side": "LONG", "timeframe": "1h",
            "donchian": {"entry_days": 20, "timeframe": "1D"},
            "exit": {"type": "ema", "period": 20, "timeframe": "1D"},
            "stop": {"atr_mult": dse.STOP_ATR, "atr_period": 14, "timeframe": "1D"},
            "risk_per_trade_pct": dse.RISK * 100, "max_position_usdt": dse.MAX_NOTIONAL,
            "order_count": 1, "deposit": DEPOSIT,
        },
        "period": {"start": str(idx[0].date()), "end": str(idx[-1].date())},
        "metrics": {
            "total_return_pct": round(total, 1),
            "avg_annual_return_pct": round(total / years, 1),
            "max_drawdown_pct": round(float(dd.max()), 1),
            "max_drawdown_from_deposit_pct": round(float((np.maximum.accumulate(pnl.values) - pnl.values).max())
                                                   / DEPOSIT * 100, 1),
            "trades": int(len(tr)),
            "win_rate_pct": round(float((tr["pnl"] > 0).mean() * 100), 1),
            "stops": int((tr["pnl"] <= 0).sum()),
            "full_grid_fills": int(len(tr)),
            "avg_trade_hours": round(float(hours.mean()), 1),
            "max_trade_days": round(float(hours.max() / 24), 1),
            "liquidations": 0,
            "period_2021_2023_pct": pct_between("2021-01-01", "2024-01-01"),
            "period_2024_2026_pct": pct_between("2024-01-01", "2027-01-01"),
            "avg_r": round(float(tr["r"].mean()), 2),
            "train": hr.period_stats(equity, DEPOSIT, tr, hr.START, hr.SPLIT),
            "holdout": hr.period_stats(equity, DEPOSIT, tr, hr.SPLIT, hr.END),
        },
        "yearly": [{"year": int(y), "return_pct": pct_between(f"{y}-01-01", f"{y + 1}-01-01")}
                   for y in sorted(set(idx.year))],
        "equity_curve": [{"date": str(t.date()), "equity": round(float(r.equity), 2),
                          "drawdown_pct": round(float(r.dd), 2)} for t, r in monthly.iterrows()],
    }
    months = len(m_ret)
    expectations = {
        "annual_return_pct": card["metrics"]["avg_annual_return_pct"],
        "max_drawdown_pct": card["metrics"]["max_drawdown_pct"],
        "worst_month_pct": round(float(m_ret.min()), 1),
        "month_p5_pct": round(float(np.percentile(m_ret, 5)), 1),
        "month_median_pct": round(float(m_ret.median()), 1),
        "month_p95_pct": round(float(np.percentile(m_ret, 95)), 1),
        "months_positive_pct": round(float((m_ret > 0).mean() * 100)),
        "three_months_normal_pct": [round(float(np.percentile(q3, 5)), 1), round(float(np.percentile(q3, 95)), 1)],
        "worst_three_months_history_pct": round(float(q3.min()), 1),
        "trades_per_month": round(len(tr) / months, 1),
        "avg_trade_days": round(float(hours.mean() / 24), 1),
        "win_rate_pct": card["metrics"]["win_rate_pct"],
    }
    return card, expectations


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    card, exp = build()
    Path(args.out).write_text(json.dumps(card, ensure_ascii=False, indent=2))
    print(json.dumps(card["metrics"], ensure_ascii=False))
    print([y["return_pct"] for y in card["yearly"]])
    print("EXPECTATIONS", json.dumps(exp, ensure_ascii=False))
