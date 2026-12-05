import pytest

from app.domain.trading.entities import OrderInfo
from app.domain.trading.planned_orders import planned_orders
from app.domain.trading.position_calculator import PositionCalculator


PYR = {"bot_type": "pyramiding", "order_count": 4, "entry_size_usdt": 10, "step_percent": 3,
       "pyramiding_multiplier": 1.5, "sl_initial": 5}


def test_short_pyramid_levels_step_from_previous_order():
    plan = planned_orders(PYR, "SHORT", [OrderInfo(1, 100.0, 10)])
    eff = 0.03 - 0.0005
    assert [p["number"] for p in plan] == [2, 3, 4]
    assert plan[0]["price"] == pytest.approx(100 * (1 - eff))
    assert plan[2]["price"] == pytest.approx(100 * (1 - eff) ** 3)
    assert [p["size_usdt"] for p in plan] == [15.0, 22.5, 33.75]


def test_levels_are_where_the_bot_triggers():
    """Цена уровня — ровно та, на которой should_add_order живого бота срабатывает."""
    calc = PositionCalculator(PYR)
    calc.add_order(OrderInfo(1, 100.0, 10))
    lvl = planned_orders(PYR, "LONG", calc.orders)[0]["price"]
    assert calc.should_add_order("LONG", lvl + 1e-9, 100.0)
    assert not calc.should_add_order("LONG", lvl - 1e-6, 100.0)


def test_dca_levels_against_position_with_growing_step():
    cfg = {"bot_type": "dca", "order_count": 4, "entry_size_usdt": 100, "step_percent": 1.55,
           "dca_multiplier": 2, "dca_multiplier_price": 1.5, "pyramiding_multiplier": 1}
    plan = planned_orders(cfg, "LONG", [OrderInfo(1, 100.0, 100)])
    p1 = 100 * (1 - 0.0155)
    p2 = p1 * (1 - 0.0155 * 1.5)
    assert plan[0]["price"] == pytest.approx(p1) and plan[1]["price"] == pytest.approx(p2)
    assert [p["size_usdt"] for p in plan] == [200, 400, 800]


def test_full_grid_or_no_orders_gives_nothing():
    assert planned_orders(PYR, "LONG", []) == []
    full = [OrderInfo(i, 100.0 + i, 10) for i in range(1, 5)]
    assert planned_orders(PYR, "LONG", full) == []
