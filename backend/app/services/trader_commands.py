"""Команды API → trader: вход, лимит, ожидание сигнала, отмена, закрытие, флаги позиции.

API проверяет, что бот принадлежит пользователю, и вызывает send(). Дальше:
  - роль all/trader (trader в этом же процессе) — команда выполняется сразу, как до разделения;
  - роль api — XADD в Redis Stream STREAM, trader читает его группой GROUP, выполняет и кладёт
    ответ в список reply:{id}; API ждёт ответ BLPOP до REPLY_TIMEOUT_SEC.

Протухание: вход, лимит и ожидание сигнала, не выполненные за ENTRY_TTL_SEC (trader был
недоступен), не выполняются — входить по старой цене опасно. Закрытие и флаги позиции не
протухают: выполнятся, как только trader поднимется (незавершённые команды он дочитывает
из pending при старте).

Команды одного бота выполняются по очереди (замок на бота), разных ботов — параллельно:
медленный webhook Cryptorg одного бота не задерживает остальных.
"""
import asyncio
import json
import logging
import time
import uuid
from typing import Any, Awaitable, Callable, Dict, Optional

from app.core.role import runs_trader

logger = logging.getLogger(__name__)

STREAM = "trader:commands"
GROUP = "trader"
CONSUMER = "trader-1"
REPLY_KEY = "trader:reply:{id}"
REPLY_TIMEOUT_SEC = 35          # webhook Cryptorg отвечает до 30 с
REPLY_TTL_SEC = 120
STREAM_MAXLEN = 1000
ENTRY_TTL_SEC = 30
EXPIRING = {"entry", "limit_entry", "signal_entry"}

Handler = Callable[[int, Dict[str, Any]], Awaitable[Dict[str, Any]]]


# ---------- выполнение (trader) ----------

async def _with_engine(bot_id: int, op: Callable):
    from app.core.database import AsyncSessionLocal
    from app.services.strategy import StrategyEngine
    async with AsyncSessionLocal() as db:
        engine = StrategyEngine(bot_id, db)
        await engine.initialize()
        return await op(engine)


async def _entry(bot_id, args):
    return await _with_engine(bot_id, lambda e: e.manual_entry(args.get("account_balance")))


async def _limit_entry(bot_id, args):
    return await _with_engine(bot_id, lambda e: e.set_limit_entry(float(args["limit_price"])))


async def _signal_entry(bot_id, args):
    return await _with_engine(bot_id, lambda e: e.arm_signal_entry())


async def _cancel_entry(bot_id, args):
    return await _with_engine(bot_id, lambda e: e.cancel_limit_entry())


async def _close(bot_id, args):
    return await _with_engine(bot_id, lambda e: e.manual_close())


async def _position_flags(bot_id, args):
    """База и биржа уже обновлены в API — здесь только живой движок бота, который держит
    позицию в памяти и сам её из базы не перечитывает."""
    from app.services.websocket import price_stream_manager
    engine = price_stream_manager.strategy_engines.get(bot_id)
    pos = engine.position if engine else None
    if not pos or pos.id != args.get("position_id"):
        return {"success": True, "applied": False}
    for f in ("is_bot_managed", "trailing_enabled", "current_sl"):
        if f in args:
            setattr(pos, f, args[f])
    return {"success": True, "applied": True}


async def _bot_updated(bot_id, args):
    from app.services.telegram_notifier import notifier
    notifier.forget(bot_id)  # имя/сетка в уведомлениях — свежие
    return {"success": True}


async def _bot_deleted(bot_id, args):
    """Бот удалён в API — его живой движок больше не должен получать тики и торговать."""
    from app.services.telegram_notifier import notifier
    from app.services.websocket import price_stream_manager
    price_stream_manager.unregister_strategy(bot_id)
    notifier.forget(bot_id)
    return {"success": True}


HANDLERS: Dict[str, Handler] = {
    "entry": _entry,
    "limit_entry": _limit_entry,
    "signal_entry": _signal_entry,
    "cancel_entry": _cancel_entry,
    "close": _close,
    "position_flags": _position_flags,
    "bot_updated": _bot_updated,
    "bot_deleted": _bot_deleted,
}

_bot_locks: Dict[int, asyncio.Lock] = {}


def _json_safe(result: Dict[str, Any]) -> Dict[str, Any]:
    return json.loads(json.dumps(result, default=str))


async def execute(cmd_type: str, bot_id: int, args: Dict[str, Any]) -> Dict[str, Any]:
    handler = HANDLERS.get(cmd_type)
    if handler is None:
        return {"success": False, "error": f"неизвестная команда {cmd_type}"}
    lock = _bot_locks.setdefault(bot_id, asyncio.Lock())
    async with lock:
        try:
            return _json_safe(await handler(bot_id, args))
        except Exception as e:
            logger.exception(f"[Command] {cmd_type} bot={bot_id} failed")
            return {"success": False, "error": str(e)}


# ---------- отправка (API) ----------

async def send(cmd_type: str, bot_id: int, args: Optional[Dict[str, Any]] = None,
               wait: bool = True) -> Dict[str, Any]:
    """Выполнить команду trader и вернуть его ответ (wait=False — не ждать ответа)."""
    args = args or {}
    if cmd_type not in HANDLERS:
        raise ValueError(f"unknown command {cmd_type}")
    if runs_trader():
        return await execute(cmd_type, bot_id, args)

    from app.core.redis import get_redis
    redis = await get_redis()
    now_ms = int(time.time() * 1000)
    cmd_id = uuid.uuid4().hex
    fields = {
        "id": cmd_id, "type": cmd_type, "bot_id": str(bot_id), "args": json.dumps(args),
        "created_ms": str(now_ms),
        "expires_ms": str(now_ms + ENTRY_TTL_SEC * 1000) if cmd_type in EXPIRING else "",
        "reply": "1" if wait else "",
    }
    await redis.xadd(STREAM, fields, maxlen=STREAM_MAXLEN, approximate=True)
    if not wait:
        return {"success": True, "queued": True}
    got = await redis.blpop(REPLY_KEY.format(id=cmd_id), timeout=REPLY_TIMEOUT_SEC)
    if not got:
        note = ("вход не выполнится: команда протухнет через 30 с" if cmd_type in EXPIRING
                else "команда выполнится, когда trader поднимется")
        return {"success": False, "timeout": True,
                "error": f"trader не ответил за {REPLY_TIMEOUT_SEC} с — {note}"}
    return json.loads(got[1])


# ---------- чтение потока (trader) ----------

class CommandConsumer:
    def __init__(self):
        self._task: Optional[asyncio.Task] = None
        self._running: set = set()

    def start(self):
        if not self._task:
            self._task = asyncio.create_task(self._loop())

    async def stop(self):
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def handle(self, redis, msg_id: str, fields: Dict[str, str]) -> None:
        cmd_type = fields.get("type", "")
        try:
            bot_id = int(fields.get("bot_id") or 0)
            args = json.loads(fields.get("args") or "{}")
        except Exception as e:
            bot_id, args, cmd_type = 0, {}, ""
            logger.error(f"[Command] bad message {msg_id}: {e}")
        expires = fields.get("expires_ms")
        if not cmd_type:
            result = {"success": False, "error": "битая команда"}
        elif expires and int(time.time() * 1000) > int(expires):
            logger.warning(f"[Command] {cmd_type} bot={bot_id} протухла — не выполняем")
            result = {"success": False, "expired": True,
                      "error": f"команда не выполнена: trader не успел за {ENTRY_TTL_SEC} с"}
        else:
            result = await execute(cmd_type, bot_id, args)
            logger.info(f"[Command] {cmd_type} bot={bot_id} → {result.get('success')}")
        if fields.get("reply") and fields.get("id"):
            key = REPLY_KEY.format(id=fields["id"])
            await redis.rpush(key, json.dumps(result, default=str))
            await redis.expire(key, REPLY_TTL_SEC)
        await redis.xack(STREAM, GROUP, msg_id)

    def _spawn(self, redis, msg_id, fields):
        t = asyncio.create_task(self.handle(redis, msg_id, fields))
        self._running.add(t)
        t.add_done_callback(self._running.discard)

    async def _loop(self):
        from app.core.redis import get_redis
        delay = 1
        backlog = True  # сначала свои незавершённые (trader упал посреди команды), потом новые
        while True:
            try:
                redis = await get_redis()
                try:
                    await redis.xgroup_create(STREAM, GROUP, id="0", mkstream=True)
                except Exception as e:
                    if "BUSYGROUP" not in str(e):
                        raise
                start = "0" if backlog else ">"
                resp = await redis.xreadgroup(GROUP, CONSUMER, {STREAM: start}, count=50,
                                              block=None if backlog else 5000)
                entries = resp[0][1] if resp else []
                if backlog and not entries:
                    backlog = False
                for msg_id, fields in entries:
                    self._spawn(redis, msg_id, fields)
                if backlog:
                    backlog = False  # pending прочитан одним заходом (count=50 хватает с запасом)
                delay = 1
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.error(f"[Command] stream error: {e} — retry in {delay}s")
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30)


command_consumer = CommandConsumer()
