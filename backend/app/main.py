import asyncio
import logging
from contextlib import asynccontextmanager
# screener/signals/trend moved to signals service

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings
from app.core.database import init_db
from app.core.redis import init_redis, close_redis
from app.api.routes import auth, bots, trading, positions, trades, websocket, accounts, bybit_accounts, wallets, portfolio, admin, ready_strategies, analytics, me, research, terminal

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
logging.getLogger("uvicorn").setLevel(logging.WARNING)
logging.getLogger("uvicorn.error").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting up...")
    # поправка часов для подписанных запросов Bybit: при старте и раз в 10 мин
    from app.adapters import bybit_clock
    bybit_clock.install()
    clock_task = asyncio.create_task(bybit_clock.resync_loop())
    await init_redis()
    logger.info("Redis initialized")

    from app.core.role import role, runs_trader, is_api_only
    from app.services.trader_status import status_publisher, event_relay
    from app.services.trader_commands import command_consumer
    from app.services.websocket import price_stream_manager
    from app.services.signal_scheduler import signal_scheduler
    from app.services.exchange_watch import exchange_watch
    from app.services.telegram_bot import telegram_bot
    from app.services.user_alerts import user_alerts
    logger.info(f"Role: {role()}")

    if role() == "trader":
        # ровно один trader: ждём аренду, пока её держит прежний (services/trader_lock)
        from app.services.trader_lock import trader_lock
        await trader_lock.acquire()
    if runs_trader():
        await price_stream_manager.restore_active_strategies()
        logger.info("Active strategies restored")
        signal_scheduler.start()
        from app.services.basket_scheduler import basket_scheduler
        basket_scheduler.start()   # корзины (bot_type=basket): ребалансировка и PnL ног
        exchange_watch.start()
        from app.services.bot_streams import bot_streams
        bot_streams.start()   # личные потоки Bybit: закрытие позиции на бирже — сразу
        # личный Telegram: привязка чатов (/start <код>) и алерты пользователям по их ботам —
        # в одном экземпляре (getUpdates двух процессов конфликтует)
        telegram_bot.start()
        user_alerts.start()
        status_publisher.start()
    if role() == "trader":
        command_consumer.start()  # в роли all команды выполняются сразу, без Redis
    if is_api_only():
        event_relay.start()

    yield

    clock_task.cancel()
    from app.api.routes.websocket import account_streams
    await account_streams.close_all()   # личные потоки счетов терминала
    from app.application.big_trades import big_trades
    await big_trades.stop()
    await event_relay.stop()
    await status_publisher.stop()
    await command_consumer.stop()
    if runs_trader():
        await user_alerts.stop()
        await telegram_bot.stop()
        await exchange_watch.stop()
        from app.services.bot_streams import bot_streams
        await bot_streams.stop()
        await signal_scheduler.stop()
        from app.services.basket_scheduler import basket_scheduler
        await basket_scheduler.stop()
    await price_stream_manager.stop()
    if role() == "trader":
        from app.services.trader_lock import trader_lock
        await trader_lock.release()
    logger.info("Shutting down...")
    await close_redis()


from app.gateway.client import GatewayError  # noqa: E402

app = FastAPI(
    title="Trading Dashboard API",
    description="Trend Pyramiding Trading Bot API",
    version="1.0.0",
    lifespan=lifespan,
)

# Ошибка шлюза бирж (ключи бирж — только в нём) → понятный ответ вместо 500
GATEWAY_STATUS = {"not_found": 404, "no_reader": 400, "forbidden": 403, "unavailable": 503}


@app.exception_handler(GatewayError)
async def gateway_exception_handler(request: Request, exc: GatewayError):
    logger.warning(f"[gateway {exc.code}] {request.method} {request.url.path} — {exc.message}")
    return JSONResponse(status_code=GATEWAY_STATUS.get(exc.code, 502), content={"detail": exc.message})


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    errors = [{"loc": e.get("loc"), "msg": e.get("msg"), "type": e.get("type")} for e in exc.errors()]
    logger.error(f"[422] {request.method} {request.url} — {errors}")
    return JSONResponse(status_code=422, content={"detail": errors})

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.BACKEND_CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router, prefix="/api/auth", tags=["auth"])
app.include_router(bots.router, prefix="/api/bots", tags=["bots"])
app.include_router(trading.router, prefix="/api/trading", tags=["trading"])
app.include_router(positions.router, prefix="/api/positions", tags=["positions"])
app.include_router(trades.router, prefix="/api/trades", tags=["trades"])
app.include_router(websocket.router, prefix="/api", tags=["websocket"])
app.include_router(accounts.router, prefix="/api/accounts", tags=["accounts"])
app.include_router(bybit_accounts.router, prefix="/api/bybit-accounts", tags=["bybit-accounts"])
app.include_router(wallets.router, prefix="/api/wallets", tags=["wallets"])
app.include_router(portfolio.router, prefix="/api/portfolio", tags=["portfolio"])
app.include_router(terminal.router, prefix="/api/terminal", tags=["terminal"])
app.include_router(admin.router, prefix="/api/admin", tags=["admin"])
app.include_router(ready_strategies.router, prefix="/api/ready-strategies", tags=["ready-strategies"])
app.include_router(analytics.router, prefix="/api/analytics", tags=["analytics"])
app.include_router(me.router, prefix="/api/me", tags=["me"])
app.include_router(research.router, prefix="/api/research", tags=["research"])


@app.get("/")
async def root():
    return {"status": "ok", "message": "Trading Dashboard API"}


@app.get("/health")
async def health():
    """503, если боты не могут работать: БД, Redis, планировщик сигналов или поток цен."""
    from sqlalchemy import text
    from app.application.monitoring.system_health import system_health
    from app.core.database import engine
    from app.core.redis import get_redis
    from app.services.trader_status import current_status

    async def db_check():
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))

    async def redis_check():
        await (await get_redis()).ping()

    st = await current_status()
    healthy, checks = await system_health(
        db_check=db_check, redis_check=redis_check,
        scheduler_running=st.scheduler_running,
        price_listener_alive=st.listener_alive,
        trader_alive=st.alive,
    )
    return JSONResponse(status_code=200 if healthy else 503,
                        content={"status": "healthy" if healthy else "unhealthy", "checks": checks})
