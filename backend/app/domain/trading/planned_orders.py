"""Где сработают оставшиеся ордера позиции — по тем же правилам, что у живого бота.

Пирамидинг: добор, когда цена прошла step_percent (минус буфер срабатывания) от цены
предыдущего ордера в сторону прибыли. DCA: страховочный ордер на шаге от предыдущего в
сторону убытка, шаг растёт × dca_multiplier_price. Каждый следующий уровень считается так,
будто предыдущий исполнился ровно на своём уровне.
"""
from typing import Dict, List

from app.domain.trading.entities import OrderInfo
from app.domain.trading.position_calculator import PositionCalculator


def planned_orders(config: Dict, side: str, orders: List[OrderInfo]) -> List[Dict]:
    calc = PositionCalculator(config)
    for o in orders:
        calc.add_order(o)
    if not calc.orders:
        return []
    out = []
    total = int(config.get("order_count") or 0)
    step = (config.get("step_percent") or 0) / 100
    buffer = config.get("order_trigger_buffer_pct", 0.05) / 100
    while len(calc.orders) < total:
        if calc.is_dca():
            price = calc.next_dca_price(side)
        else:
            last = calc.get_last_order_price()
            eff = step - buffer
            price = last * (1 + eff) if side == "LONG" else last * (1 - eff)
        if not price or price <= 0:
            break
        size = calc.calculate_next_order_size()
        number = len(calc.orders) + 1
        calc.add_order(OrderInfo(number, price, size))
        out.append({"number": number, "price": price, "size_usdt": round(size, 2)})
    return out
