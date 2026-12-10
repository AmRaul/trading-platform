"""Проверки ручного ордера терминала до отправки на биржу."""
from app.domain.terminal.orders import MAX_ORDER_USDT, OrderRequest, validate_order, validate_stops


def req(**kw):
    base = dict(symbol="SOLUSDT", side="LONG", order_type="market", amount_usdt=100, leverage=3)
    base.update(kw)
    return OrderRequest(**base)


def test_market_long_ok():
    assert validate_order(req(stop_loss=95, take_profit=110), 100) == []


def test_long_stop_above_price_rejected():
    errs = validate_order(req(stop_loss=101), 100)
    assert errs and "ниже" in errs[0]


def test_short_stops_mirrored():
    assert validate_order(req(side="SHORT", stop_loss=105, take_profit=90), 100) == []
    assert validate_order(req(side="SHORT", stop_loss=95), 100)
    assert validate_order(req(side="SHORT", take_profit=101), 100)


def test_limit_checks_stops_against_order_price():
    # лимит на покупку 90: стоп 92 выше цены ордера — ошибка, хотя ниже рынка
    assert validate_order(req(order_type="limit", price=90, stop_loss=92), 100)
    assert validate_order(req(order_type="limit", price=90, stop_loss=85), 100) == []


def test_limit_needs_price_and_sane_distance():
    assert validate_order(req(order_type="limit"), 100) == ["у лимитного ордера нужна цена"]
    assert "дальше 50%" in validate_order(req(order_type="limit", price=10), 100)[0]


def test_size_and_leverage_limits():
    assert validate_order(req(amount_usdt=MAX_ORDER_USDT + 1), 100)
    assert validate_order(req(amount_usdt=0), 100)
    assert validate_order(req(leverage=0), 100)
    assert validate_order(req(leverage=21), 100)


def test_symbol_side_type():
    assert validate_order(req(symbol="BTC-USD"), 100)
    assert validate_order(req(side="BUY"), 100)
    assert validate_order(req(order_type="stop"), 100)


def test_position_stops_against_mark():
    assert validate_stops("LONG", 100, 95, 120) == []
    assert validate_stops("LONG", 100, 101, None)
    assert validate_stops("SHORT", 100, 99, None)
    # 0 — снять, None — не менять: проверять нечего
    assert validate_stops("LONG", 100, 0, None) == []
    assert validate_stops("LONG", 100, None, 0) == []
