"""Личные WebSocket-потоки бирж: биржа сама сообщает, что на счёте что-то изменилось
(ордер, исполнение, позиция, баланс).

Содержимое событий не разбираем: событие значит «состояние счёта устарело», а само состояние
терминал берёт обычным запросом (/state). Так состояние не может разойтись с биржей из-за
пропущенного или перепутанного сообщения — поток только подсказывает, когда спросить.

pybit для этого не используем: его WebSocket ждёт соединения пустым циклом (ядро на 100 %)
и бросает ошибку входа в своём потоке. Здесь — asyncio, без потоков.
"""
import asyncio
import base64
import hashlib
import hmac
import json
import logging
import time
from dataclasses import dataclass
from typing import Callable, List, Optional

from websockets.asyncio.client import connect

from app.adapters import bybit_clock

logger = logging.getLogger(__name__)

LOGIN_TIMEOUT_SEC = 10
SILENCE_SEC = 60          # ни сообщения, ни pong — соединение мёртвое, переподключаемся
RETRY_MAX_SEC = 60
AUTH_RETRY_SEC = 300      # ключ отозван/неверен — не долбим биржу


class AuthFailed(Exception):
    pass


@dataclass
class Protocol:
    name: str
    url: str
    login: str
    subscribe: List[str]
    ping: str
    ping_every_sec: float
    login_result: Callable[[str], Optional[bool]]   # True — вошли, False — отказ, None — не про вход
    is_event: Callable[[str], bool]


def _json(raw: str) -> Optional[dict]:
    try:
        msg = json.loads(raw)
    except ValueError:
        return None
    return msg if isinstance(msg, dict) else None


# ---------- Bybit v5 ----------

BYBIT_TOPICS = ["order", "execution", "position", "wallet"]


def bybit_protocol(api_key: str, api_secret: str, testnet: bool = False) -> Protocol:
    host = "stream-testnet.bybit.com" if testnet else "stream.bybit.com"
    expires = bybit_clock.now_ms() + 10_000   # по часам Bybit: часы VPS уже уходили на секунды
    sig = hmac.new(api_secret.encode(), f"GET/realtime{expires}".encode(), hashlib.sha256).hexdigest()

    def login_result(raw: str) -> Optional[bool]:
        msg = _json(raw)
        if not msg or msg.get("op") != "auth":
            return None
        return bool(msg.get("success"))

    def is_event(raw: str) -> bool:
        msg = _json(raw)
        return bool(msg and msg.get("topic") and msg.get("data"))

    return Protocol(
        name="bybit", url=f"wss://{host}/v5/private",
        login=json.dumps({"op": "auth", "args": [api_key, expires, sig]}),
        subscribe=[json.dumps({"op": "subscribe", "args": BYBIT_TOPICS})],
        ping=json.dumps({"op": "ping"}), ping_every_sec=20,
        login_result=login_result, is_event=is_event,
    )


# ---------- Bitget v2 (классический счёт, USDT-фьючерсы — как терминал) ----------

BITGET_CHANNELS = [
    {"instType": "USDT-FUTURES", "channel": "orders", "instId": "default"},
    {"instType": "USDT-FUTURES", "channel": "orders-algo", "instId": "default"},   # плановые, стопы
    {"instType": "USDT-FUTURES", "channel": "positions", "instId": "default"},
    {"instType": "USDT-FUTURES", "channel": "account", "coin": "default"},
]


def bitget_protocol(api_key: str, api_secret: str, passphrase: str) -> Protocol:
    ts = str(int(time.time()))
    sign = base64.b64encode(hmac.new(api_secret.encode(), f"{ts}GET/user/verify".encode(),
                                     hashlib.sha256).digest()).decode()

    def login_result(raw: str) -> Optional[bool]:
        msg = _json(raw)
        if not msg:
            return None
        if msg.get("event") == "login":
            return str(msg.get("code")) == "0"
        if msg.get("event") == "error":
            return False   # до входа ошибка — это отказ во входе
        return None

    def is_event(raw: str) -> bool:
        msg = _json(raw)
        return bool(msg and msg.get("arg") and msg.get("data") is not None and "action" in msg)

    return Protocol(
        name="bitget", url="wss://ws.bitget.com/v2/ws/private",
        login=json.dumps({"op": "login", "args": [{"apiKey": api_key, "passphrase": passphrase,
                                                   "timestamp": ts, "sign": sign}]}),
        subscribe=[json.dumps({"op": "subscribe", "args": BITGET_CHANNELS})],
        ping="ping", ping_every_sec=25,
        login_result=login_result, is_event=is_event,
    )


# ---------- общий цикл ----------

async def _login(ws, proto: Protocol) -> None:
    await ws.send(proto.login)
    deadline = time.monotonic() + LOGIN_TIMEOUT_SEC
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("биржа не ответила на вход")
        raw = await asyncio.wait_for(ws.recv(), left)
        ok = proto.login_result(raw if isinstance(raw, str) else raw.decode())
        if ok is True:
            return
        if ok is False:
            raise AuthFailed(raw[:200] if isinstance(raw, str) else "auth failed")


async def _pinger(ws, proto: Protocol) -> None:
    while True:
        await asyncio.sleep(proto.ping_every_sec)
        await ws.send(proto.ping)


async def run(make_protocol: Callable[[], Protocol], on_event: Callable[[], None],
              on_live: Callable[[bool], None], label: str,
              on_message: Optional[Callable[[dict], None]] = None) -> None:
    """Держит поток, пока задачу не отменят. make_protocol вызывается на каждое подключение —
    метка времени входа всегда свежая. on_message — само событие (JSON) тем, кому мало «что-то изменилось»."""
    delay = 1.0
    while True:
        try:
            proto = make_protocol()
            async with connect(proto.url, ping_interval=None, open_timeout=15, close_timeout=5,
                               max_size=2 ** 22) as ws:
                await _login(ws, proto)
                for msg in proto.subscribe:
                    await ws.send(msg)
                logger.info("private stream %s: connected", label)
                on_live(True)
                delay = 1.0
                pinger = asyncio.create_task(_pinger(ws, proto))
                try:
                    while True:
                        raw = await asyncio.wait_for(ws.recv(), SILENCE_SEC)
                        text = raw if isinstance(raw, str) else raw.decode(errors="ignore")
                        if proto.is_event(text):
                            on_event()
                            if on_message:
                                msg = _json(text)
                                if msg:
                                    try:
                                        on_message(msg)
                                    except Exception as e:   # чужая ошибка не рвёт поток
                                        logger.error("private stream %s: handler: %s", label, e, exc_info=True)
                        elif '"success":false' in text or '"event":"error"' in text:
                            logger.warning("private stream %s: %s", label, text[:200])   # напр. отказ подписки
                finally:
                    pinger.cancel()
        except asyncio.CancelledError:
            raise
        except AuthFailed as e:
            logger.warning("private stream %s: login refused: %s", label, e)
            on_live(False)
            await asyncio.sleep(AUTH_RETRY_SEC)
            continue
        except Exception as e:
            logger.info("private stream %s: dropped (%s: %s), retry in %.0fs", label, type(e).__name__, e, delay)
        on_live(False)
        await asyncio.sleep(delay)
        delay = min(delay * 2, RETRY_MAX_SEC)
