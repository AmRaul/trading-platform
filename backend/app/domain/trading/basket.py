"""
Корзина «моментум между монетами» (bot_type=basket) — чистая логика без I/O
(services/backtester/research/xs_neutral.py, вариант MOM28).

Раз в rebalance_days на закрытии дня UTC монеты вселенной ранжируются по доходности за
lookback_days закрытых дневок. Лонг — верхние top_pct % (не меньше min_per_side), шорт — нижние,
равные доли: половина объёма бота (entry_size_usdt) в лонгах, половина в шортах.
Монета участвует, если у неё не меньше min_history_days закрытых дневок.
Монета, которая осталась в своей стороне, не перекладывается; при смене k (числа монет на сторону)
корзина собирается заново, чтобы доли остались равными.
"""
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

LONG, SHORT = "LONG", "SHORT"
DAY_MS = 86_400_000


@dataclass
class BasketTargets:
    longs: List[str]
    shorts: List[str]
    k: int
    scores: Dict[str, float]
    skipped: Dict[str, str] = field(default_factory=dict)  # монета → почему не участвует

    def side_of(self, symbol: str) -> Optional[str]:
        if symbol in self.longs:
            return LONG
        if symbol in self.shorts:
            return SHORT
        return None


def momentum(closes: List[float], lookback: int) -> float:
    """Доходность за lookback закрытых дневок: close[-1] / close[-1-lookback] − 1."""
    return closes[-1] / closes[-1 - lookback] - 1


def targets(closes: Dict[str, List[float]], cfg: Dict) -> Optional[BasketTargets]:
    """closes — закрытые дневки по монете, старая первой. None — участвующих монет меньше min_eligible."""
    lookback = cfg.get("lookback_days", 28)
    need = max(cfg.get("min_history_days", 90), lookback + 1)
    scores, skipped = {}, {}
    for sym, c in closes.items():
        if len(c) < need:
            skipped[sym] = f"мало истории: {len(c)} дневок < {need}"
        elif c[-1 - lookback] <= 0:
            skipped[sym] = "нулевая цена в истории"
        else:
            scores[sym] = momentum(c, lookback)
    n = len(scores)
    if n < cfg.get("min_eligible", 6):
        return None
    k = max(cfg.get("min_per_side", 3), n * cfg.get("top_pct", 20) // 100)
    k = min(k, n // 2)
    # при равных доходностях порядок — по символу, чтобы результат не зависел от порядка словаря
    ranked = sorted(scores, key=lambda s: (scores[s], s))
    return BasketTargets(longs=ranked[-k:][::-1], shorts=ranked[:k], k=k, scores=scores, skipped=skipped)


def percentiles(closes: Dict[str, List[float]], lookback: int, min_history: int) -> Dict[str, float]:
    """Место монеты в рейтинге доходности за lookback закрытых дневок: 0 — самая слабая, 1 — самая сильная
    (research/xs_rank_filter.py). Монеты с историей короче min_history в рейтинг не входят."""
    need = max(min_history, lookback + 1)
    scores = {s: momentum(c, lookback) for s, c in closes.items() if len(c) >= need and c[-1 - lookback] > 0}
    if len(scores) < 2:
        return {}
    ranked = sorted(scores, key=lambda s: (scores[s], s))
    return {s: i / (len(ranked) - 1) for i, s in enumerate(ranked)}


def plan(held: Dict[str, str], new: BasketTargets, prev_k: Optional[int]) -> Tuple[List[Tuple[str, str]], List[Tuple[str, str]]]:
    """held — открытые позиции {монета: сторона}. Возвращает (закрыть, открыть) — списки (монета, сторона).
    Сначала закрытия, потом открытия: так на бирже не бывает лонга и шорта одной монеты сразу."""
    rebuild = prev_k is not None and prev_k != new.k
    close = [(s, side) for s, side in held.items() if rebuild or new.side_of(s) != side]
    keep = {s for s, side in held.items() if (s, side) not in close}
    open_ = [(s, LONG) for s in new.longs if s not in keep] + [(s, SHORT) for s in new.shorts if s not in keep]
    return close, open_


def leg_usdt(entry_size_usdt: float, k: int) -> float:
    """Объём одной монеты: половина объёма бота на сторону, поровну на k монет."""
    return round(entry_size_usdt / 2 / k, 2)


def leg_pnl(side: str, size_usdt: float, entry: float, exit_: float, fee_rate: float) -> Tuple[float, float]:
    """PnL ноги после комиссий входа и выхода (как ClosePositionUseCase у paper): (pnl, fees)."""
    sign = 1 if side == LONG else -1
    fees = fee_rate * size_usdt * (1 + exit_ / entry)
    return sign * size_usdt * (exit_ - entry) / entry - fees, fees


def next_rebalance_ms(now_ms: int, rebalance_days: int) -> int:
    """Следующая ребалансировка — через rebalance_days на закрытии дня UTC (+5 минут на закрытие свечи)."""
    day_start = now_ms - now_ms % DAY_MS
    return day_start + rebalance_days * DAY_MS + 5 * 60_000
