"""Запуск шлюза бирж: python -m app.gateway (ROLE=gateway).

Без HTTP: единственный вход — очередь запросов api в Redis. Держит ENCRYPTION_KEY — его нет у api.
"""
import asyncio
import logging
import signal

from app.core.role import role

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("app.gateway")


async def main() -> None:
    if role() != "gateway":
        raise SystemExit(f"ROLE={role()}: шлюз запускается с ROLE=gateway")
    from app.adapters import bybit_clock
    from app.core.redis import close_redis, init_redis
    from app.gateway.service import gateway_service

    bybit_clock.install()   # метки подписанных запросов Bybit — по часам Bybit
    clock_task = asyncio.create_task(bybit_clock.resync_loop())
    await init_redis()
    gateway_service.start()

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    await stop.wait()

    logger.info("gateway: stopping")
    clock_task.cancel()
    await gateway_service.stop()
    await close_redis()


if __name__ == "__main__":
    asyncio.run(main())
