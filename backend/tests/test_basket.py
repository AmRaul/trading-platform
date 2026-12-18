"""Корзина «моментум между монетами» (bot_type=basket): рейтинг и план — domain/trading/basket.py,
исполнение — BasketRunner, запуск из каталога, мониторинг."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.routes.ready_strategies import launch_ready_strategy
from app.application.monitoring.bots_health import assess_bot
from app.domain.trading.basket import DAY_MS, leg_pnl, leg_usdt, next_rebalance_ms, plan, targets
from app.models import Position, Trade
from app.schemas.bot import BotCreate, StrategyConfig
from app.schemas.ready_strategy import LaunchRequest
from app.services.basket_runner import BasketRunner

CFG = {"lookback_days": 28, "rebalance_days": 7, "top_pct": 20, "min_per_side": 3,
       "min_history_days": 90, "min_eligible": 6}
NOW = 1000 * DAY_MS + 10 * 60_000


def _series(ret_28d, n=100, start=100.0):
    """n закрытий, последние 29 дают доходность ret_28d за 28 дней."""
    flat = [start] * (n - 29)
    return flat + [start * (1 + ret_28d * i / 28) for i in range(29)]


def _closes(rets):
    return {s: _series(r) for s, r in rets.items()}


# --- рейтинг и план ---

def test_targets_top_and_bottom_fifth_min_three():
    rets = {f"C{i}USDT": i / 100 for i in range(10)}  # 10 монет → k = max(3, 10*20//100=2) = 3
    t = targets(_closes(rets), CFG)
    assert t.k == 3
    assert t.longs == ["C9USDT", "C8USDT", "C7USDT"] and t.shorts == ["C0USDT", "C1USDT", "C2USDT"]
    assert t.scores["C9USDT"] == pytest.approx(0.09)


def test_targets_k_is_fifth_of_large_universe():
    t = targets(_closes({f"C{i:02d}USDT": i / 100 for i in range(27)}), CFG)
    assert t.k == 5  # 27 * 20 // 100


def test_short_history_skipped_and_too_few_coins():
    closes = _closes({f"C{i}USDT": i / 100 for i in range(6)})
    closes["NEWUSDT"] = _series(5.0, n=40)  # +500%, но 40 дневок < 90 — не участвует
    t = targets(closes, CFG)
    assert "NEWUSDT" not in t.longs and "мало истории" in t.skipped["NEWUSDT"]
    assert targets(_closes({f"C{i}USDT": 0.1 for i in range(5)}), CFG) is None  # 5 < min_eligible


def test_plan_keeps_same_side_and_flips():
    t = targets(_closes({f"C{i}USDT": i / 100 for i in range(10)}), CFG)
    held = {"C9USDT": "LONG", "C0USDT": "LONG", "C5USDT": "SHORT"}
    close, open_ = plan(held, t, prev_k=3)
    assert set(close) == {("C0USDT", "LONG"), ("C5USDT", "SHORT")}  # C0 ушла в шорт, C5 — в середину
    assert ("C9USDT", "LONG") not in open_ and ("C0USDT", "SHORT") in open_
    assert len(open_) == 5  # 2 новых лонга + 3 шорта


def test_plan_rebuilds_when_k_changes():
    t = targets(_closes({f"C{i}USDT": i / 100 for i in range(10)}), CFG)
    close, open_ = plan({"C9USDT": "LONG"}, t, prev_k=5)
    assert close == [("C9USDT", "LONG")] and ("C9USDT", "LONG") in open_


def test_leg_size_pnl_and_schedule():
    assert leg_usdt(1000, 5) == 100.0
    pnl, fees = leg_pnl("SHORT", 100, 10.0, 9.0, 0.00055)
    assert fees == pytest.approx(0.00055 * 100 * 1.9) and pnl == pytest.approx(10 - fees)
    assert next_rebalance_ms(NOW, 7) == 1007 * DAY_MS + 5 * 60_000


# --- исполнение ---

def _engine(prices, history=None, state="BASKET", runtime_state=None, exchange="paper"):
    syms = sorted(prices)
    cfg = {"bot_type": "basket", "entry_size_usdt": 600, "leverage": 2, "basket": {**CFG, "symbols": syms}}
    bot = SimpleNamespace(id=1, symbol="BTCUSDT", side="NEUTRAL", config=cfg, state=state, exchange=exchange,
                          runtime_state=runtime_state if runtime_state is not None else {"next_rebalance_ms": 0},
                          total_pnl=0.0, started_at=None, stopped_at=None)
    ok = {"success": True, "orderId": "x"}
    ex = SimpleNamespace(open_position=AsyncMock(return_value=ok), close_position=AsyncMock(return_value=ok),
                         fee_rate=0.00055)
    market = MagicMock()
    market.prices = dict(prices)
    market.history = history or {}
    market.now = NOW

    def klines(sym, tf, limit):
        closes, today = market.history[sym], market.now - market.now % DAY_MS
        # Bybit отдаёт новые первыми, последняя свеча — ещё не закрытая
        rows = [{"timestamp": today - (len(closes) - i) * DAY_MS, "close": c} for i, c in enumerate(closes)]
        rows.append({"timestamp": today, "close": 999.0})
        return list(reversed(rows))

    market.get_klines = AsyncMock(side_effect=klines)
    market.get_ticker = AsyncMock(side_effect=lambda s: {"lastPrice": str(market.prices[s])}
                                  if market.prices.get(s) else None)
    db = MagicMock()
    db.add, db.commit, db.flush, db.rollback = MagicMock(), AsyncMock(), AsyncMock(), AsyncMock()
    return SimpleNamespace(bot=bot, db=db, _executor=ex, _market=market, _publisher=SimpleNamespace(publish=AsyncMock()))


def added(eng, cls):
    return [c.args[0] for c in eng.db.add.call_args_list if isinstance(c.args[0], cls)]


RETS = {f"C{i}USDT": i / 100 for i in range(10)}


@pytest.mark.asyncio
async def test_rebalance_opens_longs_and_shorts_equal_size():
    eng = _engine({s: 10.0 for s in RETS}, history=_closes(RETS))
    r = BasketRunner(eng)
    assert r.due(NOW)
    res = await r.rebalance(NOW)
    assert res["success"] and res["longs"] == ["C9USDT", "C8USDT", "C7USDT"]
    calls = eng._executor.open_position.await_args_list
    assert len(calls) == 6 and {c.kwargs["order_volume_usdt"] for c in calls} == {100.0}  # 600/2/3
    assert sorted(c.kwargs["side"] for c in calls) == ["long"] * 3 + ["short"] * 3
    pos = added(eng, Position)
    assert {p.symbol for p in pos if p.side == "SHORT"} == {"C0USDT", "C1USDT", "C2USDT"}
    st = eng.bot.runtime_state
    assert st["k"] == 3 and st["next_rebalance_ms"] == 1007 * DAY_MS + 5 * 60_000 and not r.due(NOW + 1)
    # не закрытая дневка (close 999) в рейтинг не попала
    assert st["scores"]["C9USDT"] == pytest.approx(9.0)


@pytest.mark.asyncio
async def test_second_rebalance_closes_only_changed_legs_with_fees():
    eng = _engine({s: 10.0 for s in RETS}, history=_closes(RETS))
    r = BasketRunner(eng)
    await r.rebalance(NOW)
    eng._executor.open_position.reset_mock()
    # C9 рухнула в самые слабые, C3 стала лидером
    eng._market.history = _closes({**RETS, "C9USDT": -0.5, "C3USDT": 0.5})
    eng._market.prices["C9USDT"] = 8.0
    eng._market.now = NOW + 7 * DAY_MS
    res = await r.rebalance(NOW + 7 * DAY_MS)
    assert "C9USDT" in res["closed"] and "C9USDT" in res["opened"]  # перевернулась в шорт
    trades = added(eng, Trade)
    c9 = next(t for t in trades if t.symbol == "C9USDT")
    assert c9.side == "LONG" and c9.exit_reason == "BASKET_REBALANCE"
    assert c9.pnl == pytest.approx(100 * (8 - 10) / 10 - c9.fees) and c9.fees > 0
    assert r.positions["C9USDT"].side == "SHORT" and r.positions["C3USDT"].side == "LONG"
    assert eng.bot.total_pnl == pytest.approx(sum(t.pnl for t in trades))


@pytest.mark.asyncio
async def test_rebalance_postponed_without_price_and_without_data():
    eng = _engine({**{s: 10.0 for s in RETS}, "C9USDT": None}, history=_closes(RETS))
    r = BasketRunner(eng)
    res = await r.rebalance(NOW)
    assert not res["success"] and "C9USDT" in res["error"]
    eng._executor.open_position.assert_not_awaited()
    assert eng.bot.runtime_state["next_rebalance_ms"] == NOW + 600_000

    eng2 = _engine({s: 10.0 for s in list(RETS)[:4]}, history=_closes(dict(list(RETS.items())[:4])))
    res2 = await BasketRunner(eng2).rebalance(NOW)
    assert not res2["success"] and eng2.bot.runtime_state["next_rebalance_ms"] == NOW + 3_600_000


@pytest.mark.asyncio
async def test_manual_close_closes_all_legs():
    eng = _engine({s: 10.0 for s in RETS}, history=_closes(RETS))
    r = BasketRunner(eng)
    await r.rebalance(NOW)
    res = await r.manual_close()
    assert res["success"] and not r.positions and eng.bot.state == "IDLE"
    assert len(added(eng, Trade)) == 6 and eng.bot.runtime_state["next_rebalance_ms"] is None


@pytest.mark.asyncio
async def test_launch_only_paper():
    eng = _engine({s: 10.0 for s in RETS}, history=_closes(RETS), state="IDLE", exchange="bybit")
    res = await BasketRunner(eng).launch(NOW)
    assert not res["success"] and "paper" in res["error"]
    eng = _engine({s: 10.0 for s in RETS}, history=_closes(RETS), state="IDLE")
    res = await BasketRunner(eng).launch(NOW)
    assert res["success"] and eng.bot.state == "BASKET" and len(res["opened"]) == 6


# --- схема, запуск из каталога, мониторинг ---

def test_schema_basket_is_neutral_and_needs_config():
    cfg = {"bot_type": "basket", "entry_size_usdt": 1000, "basket": {"symbols": [f"C{i}USDT" for i in range(6)]}}
    BotCreate(name="b", symbol="BTCUSDT", side="NEUTRAL", exchange="paper", config=cfg)
    with pytest.raises(ValidationError):
        BotCreate(name="b", symbol="BTCUSDT", side="LONG", exchange="paper", config=cfg)
    with pytest.raises(ValidationError):
        BotCreate(name="b", symbol="BTCUSDT", side="NEUTRAL", exchange="paper",
                  config={"bot_type": "basket", "entry_size_usdt": 1000})
    assert StrategyConfig(**cfg).basket.lookback_days == 28


def _db():
    db = AsyncMock()
    db.add = MagicMock()
    result = MagicMock()
    result.scalar_one_or_none.return_value = MagicMock()
    db.execute = AsyncMock(return_value=result)
    return db


def _user():
    u = MagicMock()
    u.id = 7
    return u


@pytest.mark.asyncio
async def test_catalog_launch_paper_creates_one_basket_bot(monkeypatch):
    monkeypatch.setattr("app.api.routes.me.ensure_bot_capacity", AsyncMock())
    db = _db()
    req = LaunchRequest(variant_key="base", deposit_usdt=1000, exchange="paper")
    await launch_ready_strategy("xs-momentum-28", req, db, _user())
    bots = [c.args[0] for c in db.add.call_args_list]
    assert len(bots) == 1
    b = bots[0]
    assert b.state == "BASKET" and b.side == "NEUTRAL" and b.forward_test == "momentum/basket"
    assert b.runtime_state["next_rebalance_ms"] == 0 and b.config["entry_size_usdt"] == 1000
    assert len(b.config["basket"]["symbols"]) == 27 and "TONUSDT" not in b.config["basket"]["symbols"]
    with pytest.raises(HTTPException):
        await launch_ready_strategy("xs-momentum-28", LaunchRequest(variant_key="base", deposit_usdt=1000,
                                                                    exchange="bybit", bybit_account_id=3), _db(), _user())


def test_health_basket_overdue_and_failed_legs():
    base = dict(state="BASKET", config={}, has_open_position=True, registered_for_prices=False,
                scheduler_running=True, scheduler_started_ms=0, last_check=None, now_ms=NOW)
    ok = assess_bot(**base, runtime_state={"next_rebalance_ms": NOW + DAY_MS, "longs": ["A"], "shorts": ["B"]})
    assert ok["status"] == "ok"
    late = assess_bot(**base, runtime_state={"next_rebalance_ms": NOW - 2 * 3_600_000})
    assert late["status"] == "problem" and "просрочена" in late["issues"][0]
    failed = assess_bot(**base, runtime_state={"next_rebalance_ms": NOW + DAY_MS, "failed_opens": ["X"]})
    assert failed["status"] == "problem"
