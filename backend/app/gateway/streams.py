"""Личные потоки бирж (терминал): держит шлюз, api получает события через Redis.

api (account_streams) раз в HOLD_EVERY_SEC шлёт stream.hold — «счёт ещё смотрят». Шлюз держит поток,
пока продлевают (LEASE_SEC), и публикует в канал gw:stream:<биржа>:<id>:
{"event": 1} — на счёте что-то изменилось; {"live": true|false} — поток подключился/оборвался.
В роли all (локально, тесты) поток запускается прямо в процессе — run_local.
"""
import asyncio
import json
import logging
import time
from typing import Callable, Dict, Optional, Tuple

from app.adapters import private_streams

logger = logging.getLogger(__name__)

LEASE_SEC = 60
HOLD_EVERY_SEC = 20
CHANNEL = "gw:stream:{exchange}:{account_id}"

Key = Tuple[str, int]


def protocol_factory(exchange: str, acc) -> Optional[Callable[[], private_streams.Protocol]]:
    """Как подключиться к личному потоку счёта; None — нечем (Cryptorg без ключа чтения Bybit)."""
    from app.core.encryption import decrypt
    if exchange == "bitget":
        return lambda: private_streams.bitget_protocol(
            decrypt(acc.api_key), decrypt(acc.api_secret), decrypt(acc.passphrase or ""))
    if exchange not in ("bybit", "cryptorg") or not acc.api_key or not acc.api_secret:
        return None
    testnet = bool(getattr(acc, "testnet", False))   # Cryptorg торгует на Bybit: поток — по ключу чтения
    return lambda: private_streams.bybit_protocol(decrypt(acc.api_key), decrypt(acc.api_secret), testnet)


async def run_local(key: Key, user_id: int, on_event, on_live, label: str) -> None:
    from app.core.database import AsyncSessionLocal
    from app.gateway.ops import OpError, _load
    try:
        async with AsyncSessionLocal() as db:
            acc = await _load(db, key[0], key[1], user_id)
    except OpError:
        on_live(False)
        return
    make = protocol_factory(key[0], acc)
    if make is None:
        on_live(False)
        return
    await private_streams.run(make, on_event, on_live, label)


async def run_remote(key: Key, user_id: int, on_event, on_live, label: str) -> None:
    """Сторона api: продлевать поток в шлюзе и пересказывать его события."""
    from app.core.redis import get_redis
    from app.gateway.client import call
    r = await get_redis()
    pubsub = r.pubsub()
    await pubsub.subscribe(CHANNEL.format(exchange=key[0], account_id=key[1]))

    async def hold():
        while True:
            try:
                res = await call("stream.hold", timeout=10, exchange=key[0], account_id=key[1], user_id=user_id)
                if res and res.get("live") is not None:   # None — поток только создан, статус придёт сообщением
                    on_live(bool(res["live"]))
            except Exception as e:
                logger.info("stream %s: hold failed: %s", label, e)
                on_live(False)
            await asyncio.sleep(HOLD_EVERY_SEC)

    holder_task = asyncio.create_task(hold())
    try:
        async for msg in pubsub.listen():
            if msg.get("type") != "message":
                continue
            try:
                data = json.loads(msg["data"])
            except (ValueError, TypeError):
                continue
            if data.get("event"):
                on_event()
            if "live" in data:
                on_live(bool(data["live"]))
    finally:
        holder_task.cancel()
        try:
            await pubsub.unsubscribe()
            await pubsub.aclose()
        except Exception:
            pass


class StreamHolder:
    """Сторона шлюза: поток на счёт, пока api продлевает аренду."""

    def __init__(self):
        self._streams: Dict[Key, dict] = {}

    async def hold(self, exchange: str, account_id: int, user_id: int) -> dict:
        key = (exchange, int(account_id))
        s = self._streams.get(key)
        created = s is None
        if s and s["user_id"] != user_id:
            raise ValueError("чужой счёт")
        if s is None:
            s = {"user_id": user_id, "live": False, "until": 0.0}
            channel = CHANNEL.format(exchange=exchange, account_id=account_id)

            def on_event():
                asyncio.ensure_future(self._publish(channel, {"event": 1}))

            def on_live(live: bool):
                s["live"] = live
                asyncio.ensure_future(self._publish(channel, {"live": live}))
            s["task"] = asyncio.create_task(run_local(key, user_id, on_event, on_live, f"{exchange}:{account_id}"))
            self._streams[key] = s
        s["until"] = time.monotonic() + LEASE_SEC
        # только что запущенный поток ещё не подключился: «нет» сейчас перебил бы «да», которое придёт через миг
        return {"live": None if created else s["live"]}

    async def _publish(self, channel: str, data: dict) -> None:
        from app.core.redis import get_redis
        try:
            await (await get_redis()).publish(channel, json.dumps(data))
        except Exception as e:
            logger.warning("stream publish failed: %s", e)

    def sweep(self) -> None:
        now = time.monotonic()
        for key, s in list(self._streams.items()):
            if s["until"] < now or s["task"].done():
                s["task"].cancel()
                del self._streams[key]

    async def sweep_loop(self) -> None:
        while True:
            await asyncio.sleep(10)
            self.sweep()

    async def close_all(self) -> None:
        for s in self._streams.values():
            s["task"].cancel()
        self._streams.clear()


holder = StreamHolder()
