from typing import Optional, List, Tuple
from app.domain.trading.entities import OrderInfo
import logging

logger = logging.getLogger(__name__)

NO_TP_PERCENT = 100.0


class PositionCalculator:
    """Pure position math — no DB, no exchange dependencies."""

    def __init__(self, config: dict):
        self.config = config
        self.orders: List[OrderInfo] = []

    def calculate_average_price(self, orders: List[OrderInfo]) -> float:
        if not orders:
            return 0.0
        total_value = sum(o.price * o.size for o in orders)
        total_size = sum(o.size for o in orders)
        return total_value / total_size if total_size else 0.0

    def calculate_next_order_size(self) -> float:
        if not self.orders:
            return self.config["entry_size_usdt"]
        bot_type = self.config.get("bot_type", "pyramiding")
        if bot_type == "dca":
            multiplier = self.config.get("dca_multiplier", 1.0)
            return self.orders[-1].size * multiplier
        return self.orders[-1].size * self.config["pyramiding_multiplier"]

    def is_dca(self) -> bool:
        return self.config.get("bot_type", "pyramiding") == "dca"

    def is_grid_full(self) -> bool:
        return len(self.orders) >= self.config["order_count"]

    def next_dca_price(self, side: str) -> Optional[float]:
        """Цена следующего страховочного ордера: шаг от ПРЕДЫДУЩЕГО ордера,
        каждый следующий шаг × dca_multiplier_price (1.0 — равные шаги).
        order_count — всего ордеров вместе со входом."""
        if not self.orders or self.is_grid_full():
            return None
        safety_index = len(self.orders) - 1  # 0 для первого страховочного
        step = self.config["step_percent"] / 100 * self.config.get("dca_multiplier_price", 1.0) ** safety_index
        last = self.orders[-1].price
        return last * (1 - step) if side == "LONG" else last * (1 + step)

    def should_add_dca_order(self, side: str, current_price: float) -> bool:
        level = self.next_dca_price(side)
        if level is None:
            return False
        return current_price <= level if side == "LONG" else current_price >= level

    def tp_percent_for_order(self, order_number: int) -> Optional[float]:
        """DCA — тейк сразу и после каждого ордера (от новой средней);
        пирамидинг — только после последнего ордера.
        tp_percent >= 100 — тейка нет (выход по стопу/трейлингу): для шорта
        это была бы цена ≤ 0, которую биржа отклонит вместе со стопом."""
        tp = self.config.get("tp_percent")
        if tp is None or tp >= NO_TP_PERCENT:
            return None
        if self.is_dca() or order_number >= self.config["order_count"]:
            return tp
        return None

    def take_profit_price(self, side: str) -> Optional[float]:
        tp = self.tp_percent_for_order(len(self.orders)) if self.orders else None
        if tp is None:
            return None
        avg = self.calculate_average_price(self.orders)
        return avg * (1 + tp / 100) if side == "LONG" else avg * (1 - tp / 100)

    def is_take_profit_hit(self, side: str, current_price: float) -> bool:
        tp_price = self.take_profit_price(side)
        if tp_price is None:
            return False
        return current_price >= tp_price if side == "LONG" else current_price <= tp_price

    def calculate_stop_loss(
        self,
        side: str,
        orders: List[OrderInfo],
        current_price: float,
        trailing_enabled: bool = True,
    ) -> Tuple[float, str]:
        if not orders:
            return 0.0, "none"

        sl_initial = self.config.get("sl_initial")
        order_count = len(orders)

        # DCA: стоп sl_initial% от СРЕДНЕЙ цены и только после заполнения всей
        # сетки — до этого просадку закрывают страховочные ордера, а не стоп
        if self.is_dca():
            if sl_initial is None or order_count < self.config["order_count"]:
                return 0.0, "disabled"
            avg_price = self.calculate_average_price(orders)
            sl_pct = sl_initial / 100
            return (avg_price * (1 - sl_pct) if side == "LONG" else avg_price * (1 + sl_pct)), "dca"

        base_sl, base_type = self._base_stop(side, orders)
        if not (self.config.get("use_trailing", False) and trailing_enabled
                and order_count >= self.trailing_start()):
            return base_sl, base_type

        trailing_pct = self.config["trailing_percent"] / 100
        if side == "LONG":
            trailing_sl = current_price * (1 - trailing_pct)
            final_sl = max(base_sl, trailing_sl) if base_sl else trailing_sl
        else:
            trailing_sl = current_price * (1 + trailing_pct)
            final_sl = min(base_sl, trailing_sl) if base_sl else trailing_sl
        return final_sl, ("trailing" if final_sl == trailing_sl else base_type)

    def trailing_start(self) -> int:
        """С какого ордера работает трейлинг. trailing_from_order задан — с него (1 — сразу с входа);
        нет — как было всегда: со 2-го при безубытке на 2-м ордере, иначе с 3-го."""
        n = self.config.get("trailing_from_order")
        if n:
            return max(1, int(n))
        return 2 if self.config.get("sl_breakeven_on_order2", True) else 3

    def _base_stop(self, side: str, orders: List[OrderInfo]) -> Tuple[float, str]:
        """Стоп без трейлинга: (цена, тип); 0 — калькулятор стоп не ведёт."""
        order_count = len(orders)
        sl_initial = self.config.get("sl_initial")
        # sl_initial защищает только вход (order #1) и, если брейкивен на 2-м
        # ордере выключен, второй ордер. С order_count 3+ позиция всегда
        # переходит на sl_after_order3/trailing — выключение начального SL
        # не должно гасить эти более поздние, независимые слои защиты.
        if order_count == 1:
            if sl_initial is None:
                return 0.0, "disabled"
            sl_pct = sl_initial / 100
            first = orders[0]
            if side == "LONG":
                return first.price * (1 - sl_pct), "initial"
            else:
                return first.price * (1 + sl_pct), "initial"

        avg_price = self.calculate_average_price(orders)

        if order_count == 2 and self.config.get("sl_breakeven_on_order2", True):
            plus_pct = self.config.get("sl_breakeven_plus", 0.5) / 100
            if side == "LONG":
                dynamic_sl = avg_price * (1 + plus_pct)
            else:
                dynamic_sl = avg_price * (1 - plus_pct)
        elif order_count == 2:
            if sl_initial is None:
                return 0.0, "disabled"
            sl_pct = sl_initial / 100
            first = orders[0]
            if side == "LONG":
                return first.price * (1 - sl_pct), "initial"
            else:
                return first.price * (1 + sl_pct), "initial"
        else:
            offset = self.config.get("sl_after_order3", self.config.get("sl_dynamic_offset", 2.0)) / 100
            if side == "LONG":
                dynamic_sl = avg_price * (1 - offset)
            else:
                dynamic_sl = avg_price * (1 + offset)

        return dynamic_sl, "dynamic"

    def should_add_order(self, side: str, current_price: float, last_order_price: float) -> bool:
        if not self.orders:
            return False
        if len(self.orders) >= self.config["order_count"]:
            return False

        step = self.config["step_percent"] / 100
        buffer = self.config.get("order_trigger_buffer_pct", 0.05) / 100
        effective_step = step - buffer

        if side == "LONG":
            return current_price >= last_order_price * (1 + effective_step)
        else:
            return current_price <= last_order_price * (1 - effective_step)

    def is_stop_loss_hit(
        self,
        side: str,
        current_price: float,
        stop_loss: float,
        slippage_pct: float = 0.05,
    ) -> bool:
        if stop_loss == 0:
            return False
        buffer = stop_loss * (slippage_pct / 100)
        if side == "LONG":
            return current_price <= (stop_loss - buffer)
        else:
            return current_price >= (stop_loss + buffer)

    def calculate_unrealized_pnl(
        self,
        side: str,
        average_price: float,
        current_price: float,
        total_size: float,
    ) -> float:
        # total_size is the position's notional value in USDT (not coin
        # quantity), so PnL scales with % price move applied to that
        # notional — not raw price delta * size, which overstates PnL by
        # roughly a factor of average_price.
        if average_price == 0 or total_size == 0:
            return 0.0
        if side == "LONG":
            return total_size * (current_price - average_price) / average_price
        else:
            return total_size * (average_price - current_price) / average_price

    def calculate_pnl_percent(self, side: str, average_price: float, current_price: float) -> float:
        if average_price == 0:
            return 0.0
        if side == "LONG":
            return ((current_price - average_price) / average_price) * 100
        else:
            return ((average_price - current_price) / average_price) * 100

    def calculate_sl_percent(self, order_count: int) -> Optional[float]:
        """Returns None when no exchange-side stop should be sent at all —
        callers must translate that into stop.enabled=False, never into
        value="0". A percentage stop of 0 is not "no stop": on Cryptorg's
        side it's a live stop at 0% offset, which the next tick (or even
        just spread) can trigger immediately — indistinguishable on the
        wire from the legitimate order_count==2 breakeven case, which is
        also exactly 0% (stop at avg price). That collision silently
        turned "SL disabled" into "stop immediately" for orders 1-2.
        """
        sl_initial = self.config.get("sl_initial")

        # DCA: стоп от средней только при полной сетке (см. calculate_stop_loss)
        if self.is_dca():
            if sl_initial is None or order_count < self.config["order_count"]:
                return None
            return float(sl_initial)

        # order_count 3+ always runs on sl_after_order3, independent of
        # sl_initial — disabling the initial SL must not silently zero out
        # the exchange-side stop on later pyramiding orders too.
        if order_count >= 3:
            return -float(self.config.get("sl_after_order3", self.config.get("sl_breakeven_plus", 0.5)))

        if sl_initial is None:
            if order_count == 2 and self.config.get("sl_breakeven_on_order2", True):
                # Negative, like sl_after_order3 below: update_stop_and_tp's
                # sign convention is "positive = stop below entry", so
                # breakeven-plus (stop above avg price on the profit side)
                # has to cross zero, matching calculate_stop_loss's price math.
                return -float(self.config.get("sl_breakeven_plus", 0.5))
            return None
        if order_count <= 1:
            return float(sl_initial)
        return (
            -float(self.config.get("sl_breakeven_plus", 0.5))
            if self.config.get("sl_breakeven_on_order2", True)
            else float(sl_initial)
        )

    def exchange_sl_percent(self, side: str) -> Optional[float]:
        """Стоп для биржи в % от средней цены текущих ордеров: + — в сторону
        убытка, − — в сторону прибыли (брейкивен+). Считается из того же
        calculate_stop_loss без трейлинга, что и стоп бэкенда: на 2-м ордере
        стоп стоит от цены входа, а не от средней — процент от средней
        это учитывает. Трейлинг бэкенд ведёт сам по тикам. None — стопа нет."""
        if not self.orders:
            return None
        sl_price, _ = self.calculate_stop_loss(side, self.orders, self.orders[-1].price, trailing_enabled=False)
        if not sl_price:
            return None
        avg = self.calculate_average_price(self.orders)
        pct = (avg - sl_price) / avg * 100 if side == "LONG" else (sl_price - avg) / avg * 100
        return round(pct, 4)

    @staticmethod
    def sl_percent_from_price(side: str, avg_price: float, sl_price: float) -> Optional[float]:
        """Стоп для биржи в % от средней по готовой цене стопа (стоп задан на входе — от ATR).
        Знак как у exchange_sl_percent: + — в сторону убытка. None — стопа нет."""
        if not sl_price or not avg_price:
            return None
        pct = (avg_price - sl_price) / avg_price * 100 if side == "LONG" else (sl_price - avg_price) / avg_price * 100
        return round(pct, 4)

    def add_order(self, order: OrderInfo):
        self.orders.append(order)

    def get_last_order_price(self) -> Optional[float]:
        return self.orders[-1].price if self.orders else None

    def get_total_size(self) -> float:
        return sum(o.size for o in self.orders)

    def reset(self):
        self.orders = []
