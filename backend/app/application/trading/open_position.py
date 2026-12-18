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


class OpenPositionUseCase:
    async def _recover(self, bot: Bot, key: str) -> Optional[Dict]:
        """Прошлый вход с ключом key остался без ответа биржи. Исполнился и позиция на бирже есть —
        это и есть вход (ответ как у open_position). Не исполнился или позиции уже нет — None:
        отправить вход (с тем же ключом). Биржа не ответила — снова «исход неизвестен»."""
        side = bot.side.lower()
        try:
            found = await self.executor.find_order(bot.symbol, key)
            size = await self.executor.get_open_position_size(bot.symbol, side) if found and found["filled"] else None
        except Exception as e:
            return {"success": False, "uncertain": True, "error": f"не удалось проверить прошлый вход {key}: {e}"}
        if found and found["filled"]:
            if size is None:
                return {"success": False, "uncertain": True, "error": f"вход {key} исполнен, но позицию не видно"}
            if size > 0:
                logger.warning(f"[OPEN] bot={bot.id} вход {key} без ответа биржи исполнился — записываю его")
                return {"success": True, "orderId": found["order_id"], "avg_price": found["avg_price"],
                        "recovered": True}
            logger.warning(f"[OPEN] bot={bot.id} вход {key} исполнился, но позиции уже нет — вхожу заново")
            order_keys.set_pending_entry(bot, None)
            return None
        if found and not found["final"]:
            return {"success": False, "uncertain": True, "error": f"вход {key} ещё в стакане ({found['status']})"}
        if found:  # отменён или отклонён без исполнения — новый вход с новым ключом
            order_keys.set_pending_entry(bot, None)
        return None  # не найден — шлём с тем же ключом: если он всё же дойдёт дважды, биржа отвергнет дубль

    def __init__(self, executor: ExchangeExecutor, market_data: MarketData, publisher: EventPublisher):
        self.executor = executor
        self.market_data = market_data
        self.publisher = publisher

    async def execute(self, bot: Bot, calculator: PositionCalculator, db: AsyncSession,
                      size_usdt: Optional[float] = None, sl_percent: Optional[float] = None) -> Dict:
        """size_usdt / sl_percent — объём и стоп (% от цены входа) этой сделки вместо пресета:
        вход со стопом от ATR (domain/trading/atr_sizing.py)."""
        order_size_usdt = size_usdt or calculator.calculate_next_order_size()
        sl_override = sl_percent

        ticker = await self.market_data.get_ticker(bot.symbol)
        if not ticker:
            return {"success": False, "error": "Failed to get ticker price"}

        current_price = float(ticker["lastPrice"])
        bot_type = bot.config.get("bot_type", "pyramiding")
        # Страховочные (DCA) и доборы (пирамидинг) ведёт бэкенд через
        # add_to_position — одинаково для любой биржи. Здесь только вход.
        sl_percent = sl_override if sl_override else calculator.calculate_sl_percent(1)  # None means disabled
        tp_percent = calculator.tp_percent_for_order(1)

        logger.info(
            f"[OPEN] bot={bot.id} type={bot_type} symbol={bot.symbol} side={bot.side} "
            f"size={order_size_usdt:.2f} USDT price={current_price} SL={sl_percent}% TP={tp_percent}%"
        )

        keyed = order_keys.supports(self.executor)
        before = order_keys.pending_entry(bot) if keyed else None
        order_result = await self._recover(bot, before) if before else None
        if order_result is None:
            # _recover мог снять ключ (прошлый ордер отклонён или его позиции уже нет) — тогда новый
            key = (order_keys.pending_entry(bot) or order_keys.entry_key(bot.id)) if keyed else None
            order_result = await self.executor.open_position(
                symbol=bot.symbol,
                side=bot.side.lower(),
                order_volume_usdt=order_size_usdt,
                leverage=bot.config["leverage"],
                sl_percent=sl_percent,
                tp_percent=tp_percent,
                **({"client_id": key} if key else {}),
            )
            if key:
                # исход неизвестен — ключ остаётся: следующая попытка сначала ищет этот ордер
                order_keys.set_pending_entry(bot, key if (order_result or {}).get("uncertain") else None)

        if not order_result or not order_result.get("success"):
            error = (order_result or {}).get("error") or "Failed to place order"
            exchange_issues.report(bot.id, "open", f"вход не выполнен: {error}", ttl_sec=3600)
            if keyed and order_keys.pending_entry(bot) != before:
                await db.commit()
            return {"success": False, "error": error, "uncertain": bool((order_result or {}).get("uncertain"))}
        exchange_issues.clear(bot.id, "open")
        if order_result.get("recovered") and (sl_percent is not None or tp_percent is not None):
            # вход нашёлся по ключу: стоп и тейк на биржу исполнитель тогда не ставил
            st = await self.executor.update_stop_and_tp(
                symbol=bot.symbol, side=bot.side.lower(), sl_percent=sl_percent, tp_percent=tp_percent)
            if not (st and st.get("success")):
                logger.error(f"[OPEN] bot={bot.id} вход найден по ключу, но SL/TP не выставлены: {st}")

        # Исполнитель, который видит биржу (Cryptorg с ключом Bybit), отдаёт фактическую
        # среднюю цену входа — она точнее тикера до отправки команды
        if order_result.get("avg_price"):
            logger.info(f"[OPEN FILL] ticker={current_price} fill={order_result['avg_price']}")
            current_price = float(order_result["avg_price"])

        position = Position(
            bot_id=bot.id,
            symbol=bot.symbol,
            side=bot.side,
            total_size=order_size_usdt,
            average_price=current_price,
            order_count=1,
            is_open=True,
        )
        db.add(position)
        await db.flush()

        order = Order(
            position_id=position.id,
            bot_id=bot.id,
            exchange_order_id=order_result.get("orderId"),
            symbol=bot.symbol,
            side=bot.side.lower(),
            size=order_size_usdt,
            price=current_price,
            order_number=1,
            status="FILLED",
            filled_at=datetime.utcnow(),
        )
        db.add(order)

        calculator.add_order(OrderInfo(1, current_price, order_size_usdt))

        if sl_override:
            # стоп этой сделки — от фактической цены входа; дальше его не двигает никто (sl_initial = None)
            sl_price = current_price * (1 - sl_override / 100) if bot.side == "LONG" \
                else current_price * (1 + sl_override / 100)
        else:
            sl_price, _ = calculator.calculate_stop_loss(bot.side, calculator.orders, current_price)
        position.current_sl = sl_price

        bot.state = "PYRAMIDING"
        bot.started_at = datetime.utcnow()
        if keyed and order_keys.pending_entry(bot):
            order_keys.set_pending_entry(bot, None)

        await db.commit()

        state = {
            "bot_id": bot.id,
            "position_id": position.id,
            "symbol": bot.symbol,
            "side": bot.side,
            "average_price": position.average_price,
            "total_size": position.total_size,
            "current_sl": position.current_sl,
            "unrealized_pnl": 0.0,
            "order_count": position.order_count,
            "last_order_price": calculator.get_last_order_price(),
            "state": "PYRAMIDING",
        }
        await set_position_state(str(bot.id), state)

        logger.info(f"Position opened: bot={bot.id} {order_size_usdt} USDT @ {current_price}")

        await self.publisher.publish("position_opened", {
            "bot_id": bot.id,
            "symbol": bot.symbol,
            "side": bot.side,
            "price": current_price,
            "size": order_size_usdt,
            "sl": sl_price or None,
            "position_id": position.id,
        })

        return {
            "success": True,
            "order_id": order.id,
            "price": current_price,
            "size": order_size_usdt,
            "sl": sl_price,
            "position": position,
        }
