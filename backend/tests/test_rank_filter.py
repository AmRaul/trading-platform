"""Фильтр рейтинга для входа по сигналу (research/xs_rank_filter.py): шорт — только по монете из слабой
половины рейтинга доходности за 28 дней, лонг — из сильной. Рейтинг по закрытым дневкам, раз в сутки."""
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.application.signals import check_entry_signal as mod
from app.application.signals.check_entry_signal import CheckEntrySignalUseCase
from app.domain.forward_test import parse
from app.domain.ready_strategies.catalog import get_strategy, list_strategies
from app.domain.signals.entry_signal import EntrySignalResult
from app.domain.trading.basket import percentiles
from app.schemas.bot import StrategyConfig

DAY = 86_400_000
NOW = 200 * DAY + 60_000
# рост в день: AAA слабее всех … FFF сильнее всех
GROWTH = {"AAAUSDT": -0.02, "BBBUSDT": -0.01, "CCCUSDT": 0.0, "DDDUSDT": 0.005, "EEEUSDT": 0.01, "FFFUSDT": 0.02}
RANK = {"universe": list(GROWTH), "lookback_days": 28, "min_history_days": 90, "max_percentile": 0.5}
ST = {"type": "supertrend", "timeframe": "15", "trend_ema_period": None, "rank_filter": RANK}


def _daily(sym, days=101):
    g = GROWTH[sym]
    return [{"timestamp": d * DAY, "open": 1, "high": 1, "low": 1, "close": (1 + g) ** d, "volume": 1}
            for d in range(200 - days, 201)]  # последняя (день 200) ещё не закрыта


def _market(fail=None):
    md = MagicMock()

    async def klines(sym, tf, n):
        if tf == "D":
            return [] if sym == fail else _daily(sym)
        return [{"timestamp": 0, "open": 1, "high": 1, "low": 1, "close": 1, "volume": 1}]
    md.get_klines = AsyncMock(side_effect=klines)
    return md


@pytest.fixture
def signal(monkeypatch):
    monkeypatch.setattr(mod, "evaluate_entry", lambda *a: EntrySignalResult(True, reason="сигнал"))


def test_percentiles_order_and_history():
    closes = {s: [c["close"] for c in _daily(s)[:-1]] for s in GROWTH}
    closes["NEWUSDT"] = [1.0] * 50  # меньше 90 дней — не участвует
    p = percentiles(closes, 28, 90)
    assert p["AAAUSDT"] == 0 and p["FFFUSDT"] == 1 and "NEWUSDT" not in p
    assert p["CCCUSDT"] == pytest.approx(0.4)


@pytest.mark.asyncio
@pytest.mark.parametrize("sym,side,ok", [
    ("AAAUSDT", "SHORT", True), ("CCCUSDT", "SHORT", True), ("DDDUSDT", "SHORT", False),
    ("FFFUSDT", "SHORT", False), ("FFFUSDT", "LONG", True), ("AAAUSDT", "LONG", False),
])
async def test_filter_by_side(signal, sym, side, ok):
    r = await CheckEntrySignalUseCase(_market()).execute(sym, side, ST, NOW)
    assert r.triggered is ok and not r.data_missing
    assert ("рейтинг" in r.reason)


@pytest.mark.asyncio
async def test_symbol_outside_universe_does_not_enter(signal):
    r = await CheckEntrySignalUseCase(_market()).execute("XYZUSDT", "SHORT", ST, NOW)
    assert not r.triggered and "нет в рейтинге" in r.reason


@pytest.mark.asyncio
async def test_missing_daily_is_retried_not_cached(signal):
    md = _market(fail="EEEUSDT")
    uc = CheckEntrySignalUseCase(md)
    assert (await uc.execute("AAAUSDT", "SHORT", ST, NOW)).data_missing
    uc.market_data = _market()
    assert (await uc.execute("AAAUSDT", "SHORT", ST, NOW)).triggered


@pytest.mark.asyncio
async def test_rank_cached_for_the_day_and_only_on_signal(monkeypatch):
    md = _market()
    uc = CheckEntrySignalUseCase(md)
    monkeypatch.setattr(mod, "evaluate_entry", lambda *a: EntrySignalResult(False, reason="разворота нет"))
    await uc.execute("AAAUSDT", "SHORT", ST, NOW)
    daily_calls = lambda: sum(1 for c in md.get_klines.await_args_list if c.args[1] == "D")
    assert daily_calls() == 0  # без сигнала рейтинг не нужен
    monkeypatch.setattr(mod, "evaluate_entry", lambda *a: EntrySignalResult(True, reason="сигнал"))
    await uc.execute("AAAUSDT", "SHORT", ST, NOW)
    await uc.execute("BBBUSDT", "SHORT", ST, NOW + 3_600_000)
    assert daily_calls() == len(GROWTH)  # второй сигнал в тот же день — из кэша
    await uc.execute("BBBUSDT", "SHORT", ST, NOW + DAY)
    assert daily_calls() == 2 * len(GROWTH)


@pytest.mark.asyncio
async def test_without_filter_unchanged(signal):
    cfg = {k: v for k, v in ST.items() if k != "rank_filter"}
    md = _market()
    r = await CheckEntrySignalUseCase(md).execute("FFFUSDT", "SHORT", cfg, NOW)
    assert r.triggered and r.reason == "сигнал"
    assert all(c.args[1] != "D" for c in md.get_klines.await_args_list)


def test_catalog_strategy_and_original_untouched():
    base, rank = get_strategy("alt-short-pyramid-5"), get_strategy("alt-short-pyramid-5-rank")
    slugs = [s.slug for s in list_strategies()]
    assert slugs.index("alt-short-pyramid-5-rank") == slugs.index("alt-short-pyramid-5") + 1
    assert "rank_filter" not in base.bot_preset["entry_signal"]
    rf = rank.bot_preset["entry_signal"]["rank_filter"]
    assert rf["max_percentile"] == 0.5 and len(rf["universe"]) == 27 and "SOLUSDT" in rf["universe"]
    assert {l.symbol for l in rank.launch_legs} == {l.symbol for l in base.launch_legs}
    v = rank.variants[0]
    assert v.backtest()["metrics"]["trades"] > 0 and parse(v.paper_forward_test) == ("rank", "short")
    # пресет проходит схему бота, фильтр не теряется
    cfg = StrategyConfig(**rank.variant_preset(v, rank.launch_legs[0]))
    assert cfg.entry_signal.rank_filter.max_percentile == 0.5
