from typing import Dict, Optional
from datetime import datetime
from sqlalchemy.ext.asyncio import AsyncSession
from app.ports.exchange_executor import ExchangeExecutor
from app.ports.market_data import MarketData
from app.ports.event_publisher import EventPublisher
from app.domain.trading.entities import OrderInfo
from app.domain.trading.position_calculator import PositionCalculator
from app.models import Bot, Position, Order
from app.core.redis import set_position_state
from app.services import exchange_issues
from app.application.trading import order_keys
import logging

logger = logging.getLogger(__name__)


class AddPyramidingOrderUseCase:
    """Добавляет ордер к позиции: добор пирамидинга или страховочный DCA."""
    def __init__(self, executor: ExchangeExecutor, market_data: MarketData, publisher: EventPublisher):
        self.executor = executor
        self.market_data = market_data
        self.publisher = publisher

    async def execute(
        self,
        bot: Bot,
        position: Position,
        calculator: PositionCalculator,
        trigger_price: float,
        db: AsyncSession,
        client_id: Optional[str] = None,
        recheck: bool = False,
    ) -> Dict:
        """client_id — ключ ордера (order_keys.add_key); recheck — прошлая попытка с этим ключом
        осталась без ответа биржи: сначала ищем тот ордер и, если он исполнился, записываем его."""
        order_size_usdt = calculator.calculate_next_order_size()
        order_number = len(calculator.orders) + 1

        logger.info(
            f"[AVG ORDER] bot={bot.id} symbol={bot.symbol} side={bot.side} "
            f"order=#{order_number} size={order_size_usdt:.2f} USDT price={trigger_price}"
        )

        keyed = bool(client_id) and order_keys.supports(self.executor)
        order_result = None
        if keyed and recheck:
            try:
                found = await self.executor.find_order(bot.symbol, client_id)
            except Exception as e:
                found = {"error": e}
            if found and "error" in found:
                order_result = {"success": False, "uncertain": True,
                                "error": f"не удалось проверить прошлый добор {client_id}: {found['error']}"}
            elif found and found["filled"]:
                logger.warning(f"[AVG ORDER] bot={bot.id} добор {client_id} без ответа биржи исполнился — записываю его")
                order_result = {"success": True, "orderId": found["order_id"], "fill_price": found["avg_price"]}
            elif found and not found["final"]:
                order_result = {"success": False, "uncertain": True,
                                "error": f"добор {client_id} ещё в стакане ({found['status']})"}
            elif found:  # отменён или отклонён без исполнения — новый ордер нужен с новым ключом
                return {"success": False, "error": f"прошлый добор {client_id} не исполнен: {found['status']}"}
        if order_result is None:
            order_result = await self.executor.add_to_position(
                symbol=bot.symbol,
                side=bot.side.lower(),
                amount_usdt=order_size_usdt,
                **({"client_id": client_id} if keyed else {}),
            )
        if not order_result or not order_result.get("success"):
            error = (order_result or {}).get("error") or "Exchange rejected order"
            logger.error(f"Failed to place pyramiding order: {error}")
            exchange_issues.report(bot.id, "add", f"ордер #{order_number} не исполнен: {error}")
            return {"success": False, "error": error, "uncertain": bool((order_result or {}).get("uncertain"))}
        exchange_issues.clear(bot.id, "add")

        if order_result.get("fill_price"):
            fill_price = float(order_result["fill_price"])  # фактическая цена добора с биржи
        else:
            ticker = await self.market_data.get_ticker(bot.symbol)
            fill_price = float(ticker["lastPrice"]) if ticker and ticker.get("lastPrice") else trigger_price
        logger.info(
            f"[AVG FILL] trigger={trigger_price} fill={fill_price} "
            f"slippage={fill_price - trigger_price:+.6f}"
        )

        order = Order(
            position_id=position.id,
            bot_id=bot.id,
            exchange_order_id=order_result.get("orderId"),
            symbol=bot.symbol,
            side=bot.side.lower(),
            size=order_size_usdt,
            price=fill_price,
            order_number=order_number,
            status="FILLED",
            filled_at=datetime.utcnow(),
        )
        db.add(order)

        calculator.add_order(OrderInfo(order_number, fill_price, order_size_usdt))

        avg_price = calculator.calculate_average_price(calculator.orders)
        total_size = calculator.get_total_size()
        sl_price, _ = calculator.calculate_stop_loss(
            bot.side, calculator.orders, fill_price,
            trailing_enabled=position.trailing_enabled,
        )

        position.average_price = avg_price
        position.total_size = total_size
        position.current_sl = sl_price
        position.order_count = order_number

        sl_pct = calculator.exchange_sl_percent(bot.side)
        max_orders = bot.config.get("order_count", 4)
        # Пирамидинг — TP только на последнем ордере; DCA — после каждого (от новой средней)
        tp_pct = calculator.tp_percent_for_order(order_number)

        logger.info(
            f"[SL/TP UPDATE] order={order_number}/{max_orders} sl={sl_pct}% "
            f"tp={'disabled' if tp_pct is None else f'{tp_pct}%'}"
        )

        update_result = await self.executor.update_stop_and_tp(
            symbol=bot.symbol,
            side=bot.side.lower(),
            sl_percent=sl_pct,
            tp_percent=tp_pct,
        )
        if not (update_result and update_result.get("success")):
            logger.warning("Failed to update SL/TP on exchange")

        await db.commit()

        # Recompute against the fresh avg_price/total_size from this fill —
        # position.unrealized_pnl still holds the pre-fill value, and
        # positions.py/bots.py prefer this Redis state over Postgres, so a
        # stale value here shows wrong PnL until the next price tick.
        unrealized_pnl = calculator.calculate_unrealized_pnl(bot.side, avg_price, fill_price, total_size)
        position.unrealized_pnl = unrealized_pnl

        state = {
            "bot_id": bot.id,
            "position_id": position.id,
            "symbol": bot.symbol,
            "side": bot.side,
            "average_price": avg_price,
            "total_size": total_size,
            "current_sl": sl_price,
            "unrealized_pnl": unrealized_pnl,
            "order_count": order_number,
            "last_order_price": calculator.get_last_order_price(),
            "state": "PYRAMIDING",
        }
        await set_position_state(str(bot.id), state)

        logger.info(
            f"Pyramiding order added: #{order_number} @ {fill_price} "
            f"(trigger: {trigger_price}), avg: {avg_price}, SL: {sl_price}"
        )

        await self.publisher.publish("pyramiding_order_added", {
            "bot_id": bot.id,
            "symbol": bot.symbol,
            "side": bot.side,
            "order_number": order_number,
            "price": fill_price,
            "trigger_price": trigger_price,
            "size": order_size_usdt,
            "new_average_price": avg_price,
            "new_sl": sl_price,
            "total_size": total_size,
            "last_order_price": fill_price,
            "unrealized_pnl": unrealized_pnl,
        })

        return {"success": True, "order_number": order_number, "fill_price": fill_price}
