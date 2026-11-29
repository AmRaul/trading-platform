"""Разбор качества входов (анализ, не подбор): MAE/MFE у сигналов Donchian 20/10 и шорта альтов.
Только обучающий период (2021-01 → 2024-07) — отложенный остаётся чистым для проверки выводов.

Для каждого входа — путь цены от open бара входа на фиксированный горизонт, независимо от выхода бота:
  MFE — максимальный ход в нашу сторону, MAE — против нас; в единицах волатильности:
  Donchian — ATR14 дневок на момент входа (%), горизонт 30 дней;
  шорт альтов — U монеты (медианный дневной диапазон, как у живого бота), горизонт 5 дней.
Главное: «MAE до +2» — как далеко цена ушла против нас, ПРЕЖДЕ чем дала +2 единицы.
Это и есть вопрос «выживет ли короткий стоп у хороших входов».
Признаки свечи сигнала: где закрылась в своём диапазоне (CLV 0 — у минимума, 1 — у максимума)
и объём к среднему за 20 дней.
"""
import json

import numpy as np
import pandas as pd

import donchian_pyramid as dp
import hypothesis_runner as hr
import long_trend_classic as lt
import short_portfolio as sp
import trend_pullback_pyramid as tpp

ALT = ["SOL", "AVAX", "LINK", "ETH", "XRP"]


def excursions(hi, lo, ep, side, unit, targets=(1, 2, 3, 4)):
    """hi/lo — массивы пути; side 1 лонг, −1 шорт; unit в долях цены."""
    fav = ((hi - ep) / ep if side == 1 else (ep - lo) / ep) / unit
    adv = ((ep - lo) / ep if side == 1 else (hi - ep) / ep) / unit
    out = {"mfe": float(fav.max()), "mae": float(adv.max())}
    for t in targets:
        hit = np.where(fav >= t)[0]
        out[f"hit{t}"] = bool(len(hit))
        k = hit[0] if len(hit) else len(fav) - 1
        # MAE до достижения цели (включая бар достижения — консервативно)
        out[f"mae_before{t}"] = float(adv[: k + 1].max()) if len(hit) else np.nan
        out[f"bars_to{t}"] = int(k) if len(hit) else np.nan
    return out


def donchian_entries():
    rows = []
    for coin in lt.COINS:
        h1 = lt.load(coin)
        raw = pd.read_csv(hr.csv_path(coin), parse_dates=["timestamp"]).drop_duplicates("timestamp")
        vol1h = raw.set_index("timestamp")["volume"].resample("1h").sum().reindex(h1.index).fillna(0).values
        vavg = pd.Series(vol1h).rolling(24 * 20).mean().values
        e, x, t = lt.signals(h1, "V2_donch20_10")
        _, trades = lt.simulate(h1, np.nan_to_num(e, nan=0).astype(bool), np.nan_to_num(x, nan=0).astype(bool), t)
        d = lt.ohlc(h1.reset_index(), "1D")
        tr = np.maximum(d.high - d.low, np.maximum(abs(d.high - d.close.shift()), abs(d.low - d.close.shift())))
        atr = lt.to_1h((tr / d.close).rolling(14).mean(), "1D", h1)
        idx = {t_: i for i, t_ in enumerate(h1.index)}
        o, h, l, c = (h1[k].values for k in ("open", "high", "low", "close"))
        for _, r in trades.iterrows():
            i = idx[r["entry"]]
            if not (hr.START <= r["entry"] < hr.SPLIT) or np.isnan(atr[i - 1]):
                continue
            j = min(len(h1), i + 24 * 30)
            ex = excursions(h[i:j], l[i:j], o[i], 1, atr[i - 1])
            rng = h[i - 1] - l[i - 1]
            rows.append({"coin": coin, "t": r["entry"], "pnl": r["pnl"], **ex,
                         "clv": (c[i - 1] - l[i - 1]) / rng if rng > 0 else 0.5,
                         "vol_ratio": vol1h[i - 1] / vavg[i - 1] if vavg[i - 1] else np.nan})
    return pd.DataFrame(rows)


def alt_short_entries():
    rows = []
    for coin in ALT:
        df = sp.load_15m(coin)
        df = df[(df["timestamp"] >= sp.START) & (df["timestamp"] < hr.SPLIT + pd.Timedelta(days=6))].reset_index(drop=True)
        sig = tpp.regime(df)[1] & tpp.triggers(df)["st"][1]
        cfg = sp.coin_cfg(df, "p1")
        cfg["step_percent"] = 0.5  # как у живого бота (база alt_short)
        u = dp.vol_unit(df) / 100
        o, h, l, c, v = (df[k].values for k in ("open", "high", "low", "close", "volume"))
        vavg = pd.Series(v).rolling(96 * 20).mean().values
        busy_until = -1
        for i in np.where(sig)[0]:
            if i <= busy_until or i + 1 >= len(df) or df["timestamp"].iloc[i] >= hr.SPLIT:
                continue
            t = sp.one_trade(df, i, cfg)  # вход как у бота — на close бара сигнала
            busy_until = t[0] if t else i
            j = min(len(df), i + 1 + 96 * 5)
            ex = excursions(h[i + 1:j], l[i + 1:j], c[i], -1, u)
            rng = h[i] - l[i]
            rows.append({"coin": coin, "t": df["timestamp"].iloc[i], "pnl": t[1] if t else np.nan, **ex,
                         "clv": (c[i] - l[i]) / rng if rng > 0 else 0.5,
                         "vol_ratio": v[i] / vavg[i] if vavg[i] else np.nan})
    return pd.DataFrame(rows)


def summary(df, side_name):
    q = lambda s, p: round(float(np.nanpercentile(s, p)), 2) if s.notna().any() else None
    out = {"entries": len(df), "win_rate_bot_pct": round(float((df["pnl"] > 0).mean() * 100), 1)}
    for t in (1, 2, 3, 4):
        out[f"reach_+{t}_pct"] = round(float(df[f"hit{t}"].mean() * 100), 1)
    g = df[df["hit2"]]
    out["mae_before_+2 (у входов, давших +2)"] = {"p50": q(g["mae_before2"], 50), "p75": q(g["mae_before2"], 75),
                                                   "p90": q(g["mae_before2"], 90)}
    for s in (0.5, 1.0, 1.5):
        out[f"дали +2, не уйдя против дальше {s}, % от всех входов"] = \
            round(float(((df["hit2"]) & (df["mae_before2"] <= s)).mean() * 100), 1)
    bad = df[~df["hit2"]]
    out["MAE у входов, не давших +2"] = {"p50": q(bad["mae"], 50), "p75": q(bad["mae"], 75)}
    out["часов до +2, медиана"] = q(g["bars_to2"] / (1 if side_name == "donchian" else 4), 50)
    out["MFE медиана / p75 / p90"] = [q(df["mfe"], 50), q(df["mfe"], 75), q(df["mfe"], 90)]
    # признаки свечи сигнала — по третям
    for col in ("clv", "vol_ratio"):
        try:
            bins = pd.qcut(df[col], 3, labels=["низ", "середина", "верх"])
        except ValueError:
            continue
        out[f"по {col}"] = {str(b): {"n": int(len(x)), "range": [round(float(x[col].min()), 2), round(float(x[col].max()), 2)],
                                     "reach_+2_pct": round(float(x["hit2"].mean() * 100), 1),
                                     "clean_+2_pct (MAE≤1)": round(float((x["hit2"] & (x["mae_before2"] <= 1)).mean() * 100), 1),
                                     "mae_p50": q(x["mae"], 50)}
                            for b, x in df.groupby(bins, observed=True)}
    return out


if __name__ == "__main__":
    don = donchian_entries()
    alt = alt_short_entries()
    res = {"donchian_long (ATR14 дневок, 30 дней)": summary(don, "donchian"),
           "alt_short (U монеты, 5 дней)": summary(alt, "alt")}
    print(json.dumps(res, ensure_ascii=False, indent=1, default=str))
