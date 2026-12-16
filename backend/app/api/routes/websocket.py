from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from app.services.websocket import manager, price_stream_manager
from app.core.redis import get_position_state
from app.core.database import AsyncSessionLocal
from app.api.deps import user_from_access_token
import asyncio
import logging
import re
from typing import Optional

from app.adapters import private_streams
from app.application.account_streams import AccountStreams, MAX_WATCHED_PER_CONNECTION

logger = logging.getLogger(__name__)

router = APIRouter()

AUTH_TIMEOUT_SEC = 10
UNAUTHORIZED = 4401  # клиент: обновить access-токен и переподключиться

# Подписка на цену запускает поток монеты — тот же, из которого цены получают боты.
# Только настоящие монеты Bybit и не больше MAX_PRICE_SUBS на подключение: иначе одно
# подключение может завалить поток цен мусором и замедлить ботов.
MAX_PRICE_SUBS = 30
SYMBOL_RE = re.compile(r"^[A-Z0-9]{2,25}USDT$")


async def price_symbol(raw, websocket) -> Optional[str]:
    """Символ для подписки или None (не монета / не торгуется на Bybit / лимит подписок)."""
    if not isinstance(raw, str):
        return None
    symbol = raw.strip().upper()
    if not SYMBOL_RE.match(symbol):
        return None
    if websocket in manager.price_subscribers.get(symbol, ()):
        return symbol  # уже подписан
    if manager.price_subscription_count(websocket) >= MAX_PRICE_SUBS:
        return None
    from app.application.market_symbols import listed
    known = await listed("bybit")
    if known is not None and symbol not in known:
        return None
    return symbol  # список монет недоступен — хватает проверки формата и лимита


# ---------- личные потоки счетов (терминал) ----------

def _send_to(ws, msg):
    return manager.send_personal_message(msg, ws)


account_streams = AccountStreams(notify=_send_to)


def stream_source(exchange: str, acc):
    """(ident, make_protocol) для личного потока счёта или None — потока нет (нет ключа чтения).
    Cryptorg торгует на Bybit: поток — по ключу чтения Bybit этого счёта."""
    from app.core.encryption import decrypt
    if exchange == "bitget":
        ident = (acc.api_key, acc.api_secret, acc.passphrase)
        return ident, lambda: private_streams.bitget_protocol(
            decrypt(acc.api_key), decrypt(acc.api_secret), decrypt(acc.passphrase or ""))
    if not acc.api_key or not acc.api_secret:
        return None
    testnet = bool(getattr(acc, "testnet", False))
    ident = (acc.api_key, acc.api_secret, testnet)
    return ident, lambda: private_streams.bybit_protocol(decrypt(acc.api_key), decrypt(acc.api_secret), testnet)


async def watch_account(data: dict, websocket: WebSocket, user) -> None:
    """{"type": "watch_account", "exchange", "account_id"} — только свой счёт и не больше
    MAX_WATCHED_PER_CONNECTION на подключение. Чужой или несуществующий — молча игнорируем."""
    from fastapi import HTTPException
    from app.api.routes.terminal import EXCHANGES, _account
    exchange, account_id = data.get("exchange"), data.get("account_id")
    if exchange not in EXCHANGES or not isinstance(account_id, int) or isinstance(account_id, bool):
        return
    key = (exchange, account_id)
    if account_streams.watched_by(websocket) >= MAX_WATCHED_PER_CONNECTION:
        return
    try:
        async with AsyncSessionLocal() as db:
            acc = await _account(db, user, exchange, account_id)
    except HTTPException:
        return
    source = stream_source(exchange, acc)
    if source is None:
        await manager.send_personal_message(
            {"type": "account_stream", "exchange": exchange, "account_id": account_id, "live": False}, websocket)
        return
    await account_streams.watch(websocket, key, *source)


async def authenticate(websocket: WebSocket):
    """Первое сообщение — {"type": "auth", "token": <access>}. Токен не в URL: URL пишется в логи nginx."""
    try:
        first = await asyncio.wait_for(websocket.receive_json(), timeout=AUTH_TIMEOUT_SEC)
    except Exception:
        return None
    if not isinstance(first, dict) or first.get("type") != "auth":
        return None
    async with AsyncSessionLocal() as db:
        return await user_from_access_token(first.get("token"), db)


@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    """Main WebSocket endpoint for real-time updates"""
    await websocket.accept()
    user = await authenticate(websocket)
    if not user:
        await websocket.close(code=UNAUTHORIZED)
        return
    await manager.connect(websocket, user.id)
    await manager.send_personal_message({"type": "authenticated"}, websocket)

    try:
        while True:
            # Receive messages from client
            data = await websocket.receive_json()

            message_type = data.get("type")

            if message_type == "subscribe_price":
                # Subscribe to price updates for a symbol
                symbol = await price_symbol(data.get("symbol"), websocket)
                if symbol:
                    manager.subscribe_to_price(symbol, websocket)
                    await price_stream_manager.start_price_stream(symbol)

                    await manager.send_personal_message(
                        {"type": "subscribed", "symbol": symbol},
                        websocket
                    )

            elif message_type == "watch_account":
                await watch_account(data, websocket, user)

            elif message_type == "unwatch_account":
                ex, acc_id = data.get("exchange"), data.get("account_id")
                if isinstance(ex, str) and isinstance(acc_id, int):
                    account_streams.unwatch(websocket, (ex, acc_id))

            elif message_type == "subscribe_bot":
                # Subscribe to bot updates
                bot_id = data.get("bot_id")
                if bot_id and await manager.owner_of(bot_id) == user.id:
                    # Get current state from Redis
                    state = await get_position_state(str(bot_id))

                    if state:
                        await manager.send_personal_message(
                            {"type": "bot_state", "bot_id": bot_id, "state": state},
                            websocket
                        )

            elif message_type == "ping":
                # Heartbeat
                await manager.send_personal_message(
                    {"type": "pong"},
                    websocket
                )

    except WebSocketDisconnect:
        manager.disconnect(websocket)
        account_streams.unwatch_all(websocket)
        logger.info("Client disconnected")
    except Exception as e:
        logger.error(f"WebSocket error: {e}")
        manager.disconnect(websocket)
        account_streams.unwatch_all(websocket)
