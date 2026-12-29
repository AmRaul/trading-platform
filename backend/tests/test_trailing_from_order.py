"""Трейлинг с N-го ордера (trailing_from_order): без настройки — как раньше."""
import pytest

from app.domain.trading.position_calculator import OrderInfo as _OI, PositionCalculator


def OrderInfo(price, size):
    return _OI(price=price, size=size, order_number=1)


def cfg(**kw):
    c = {"order_count": 4, "step_percent": 1, "pyramiding_multiplier": 1, "sl_initial": 5,
         "sl_after_order3": 2, "sl_breakeven_on_order2": True, "use_trailing": True, "trailing_percent": 2}
    c.update(kw)
    return c


def one(price=100.0):
    return [OrderInfo(price=price, size=10)]


def test_default_no_trailing_on_first_order():
    sl, kind = PositionCalculator(cfg()).calculate_stop_loss("LONG", one(), 120)
    assert (sl, kind) == (pytest.approx(95), "initial")


def test_from_first_order_long_trails_above_initial():
    c = PositionCalculator(cfg(trailing_from_order=1))
    assert c.calculate_stop_loss("LONG", one(), 100)[0] == pytest.approx(98)   # тесней начального 95
    sl, kind = c.calculate_stop_loss("LONG", one(), 120)
    assert (sl, kind) == (pytest.approx(117.6), "trailing")


def test_from_first_order_short():
    c = PositionCalculator(cfg(trailing_from_order=1))
    sl, kind = c.calculate_stop_loss("SHORT", one(), 80)
    assert (sl, kind) == (pytest.approx(81.6), "trailing")


def test_from_first_order_without_initial_stop():
    """Стоп задан на входе (ATR) — калькулятор его не ведёт, трейлинг всё равно работает в обе стороны."""
    for side, price, want in (("LONG", 120, 117.6), ("SHORT", 80, 81.6)):
        sl, kind = PositionCalculator(cfg(sl_initial=None, trailing_from_order=1)).calculate_stop_loss(side, one(), price)
        assert (sl, kind) == (pytest.approx(want), "trailing")


def test_default_second_order_follows_breakeven_flag():
    two = [OrderInfo(price=100, size=10), OrderInfo(price=101, size=10)]
    assert PositionCalculator(cfg()).calculate_stop_loss("LONG", two, 130)[1] == "trailing"
    assert PositionCalculator(cfg(sl_breakeven_on_order2=False)).calculate_stop_loss("LONG", two, 130)[1] == "initial"
    assert PositionCalculator(cfg(sl_breakeven_on_order2=False, trailing_from_order=2)).calculate_stop_loss(
        "LONG", two, 130)[1] == "trailing"


def test_trailing_from_later_order_waits():
    three = [OrderInfo(price=100, size=10), OrderInfo(price=101, size=10), OrderInfo(price=102, size=10)]
    sl, kind = PositionCalculator(cfg(trailing_from_order=4)).calculate_stop_loss("LONG", three, 130)
    assert kind == "dynamic" and sl == pytest.approx(101 * 0.98)
