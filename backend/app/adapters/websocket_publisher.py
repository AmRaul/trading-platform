import logging

logger = logging.getLogger(__name__)

_manager = None


def _get_manager():
    global _manager
    if _manager is None:
        from app.services.websocket import manager
        _manager = manager
    return _manager


class WebSocketPublisherAdapter:
    """Adapts ConnectionManager.broadcast_event to the EventPublisher port."""

    async def publish(self, event_type: str, data: dict) -> None:
        try:
            from app.core.role import is_trader_only
            if is_trader_only():
                # браузеры подключены к API, а не к trader — событие идёт через Redis (EventRelay)
                from app.services.trader_status import publish_event
                await publish_event(event_type, data)
            else:
                await _get_manager().broadcast_event(event_type, data)
        except Exception as e:
            logger.error(f"Error publishing event {event_type}: {e}")
        try:
            # вход/добор/выход — ещё и в Telegram; notify не ждёт отправки
            from app.services.telegram_notifier import notifier
            notifier.notify(event_type, data)
        except Exception as e:
            logger.error(f"Error notifying {event_type}: {e}")
