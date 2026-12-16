"""Личные потоки Bybit для ботов (trader): закрытие позиции на бирже бот узнаёт сразу.

Стоп и тейк бот ловит сам по цене. Слепое место — позиция, закрытая на бирже без него: сработал
биржевой стоп раньше тика, ликвидация, закрыли руками. Раньше это находила сверка раз в минуту
(get_open_position_size), а сделка закрывалась по текущей цене, не по цене исполнения.

Теперь по каждому счёту, где у бота открыта позиция, держим поток Bybit (topics position, execution):
- позиция монеты стала 0 → бот на ближайшем тике сверяется с биржей (REST) — закрывает только если
  REST подтвердил: одному потоку не верим;
- цена выхода — средняя по закрывающим исполнениям с биржи, а не текущая;
- пока поток жив, плановая сверка реже (RECONCILE_LIVE_SEC в strategy.py); упал — как раньше.

Счета: Bybit и Cryptorg с ключом Bybit-ликвидности (только чтение). Bitget — позже.
"""
import asyncio
import logging
import time
from typing import Callable, Dict, List, Optional, Set, Tuple

from app.adapters import private_streams

logger = logging.getLogger(__name__)

SYNC_EVERY_SEC = 10         # какие счета слушать: появилась позиция — поток через ≤10 с
FILLS_KEEP_SEC = 120        # закрывающие исполнения — для цены выхода

AccountKey = Tuple[str, int]     # ("bybit", bybit_account_id) | ("cryptorg", account_id)


def account_key(bot) -> Optional[AccountKey]:
    if bot.exchange == "bybit" and bot.bybit_account_id:
        return "bybit", bot.bybit_account_id
    if bot.exchange == "cryptorg" and bot.account_id:
        return "cryptorg", bot.account_id
    return None


def _num(x) -> float:
    try:
        return float(x or 0)
    except (TypeError, ValueError):
        return 0.0


def flat_sides(row: dict) -> Set[str]:
    """Стороны, которых по строке topic=position на бирже больше нет: {"LONG"}, {"SHORT"} или обе
    (односторонний режим: при нуле сторона пустая — монета пуста целиком)."""
    if _num(row.get("size")) > 0:
        return set()
    idx = int(_num(row.get("positionIdx")))
    return {"LONG"} if idx == 1 else {"SHORT"} if idx == 2 else {"LONG", "SHORT"}


class BotStreams:
    def __init__(self, engines: Callable[[], Dict[int, object]], on_flat: Callable[[object], None], runner=None):
        """engines() — движки ботов trader'а; on_flat(engine) — сказать боту «на бирже пусто»."""
        self._engines = engines
        self._on_flat = on_flat
        self._run = runner or private_streams.run
        self._tasks: Dict[AccountKey, asyncio.Task] = {}
        self._live: Set[AccountKey] = set()
        self._fills: Dict[Tuple[AccountKey, str, str], List[Tuple[float, float, float]]] = {}
        self._loop_task: Optional[asyncio.Task] = None

    # ---------- для движка ----------

    def live(self, bot) -> bool:
        key = account_key(bot)
        return key is not None and key in self._live

    def exit_price(self, bot) -> Optional[float]:
        """Средняя цена закрывающих исполнений позиции бота за последние FILLS_KEEP_SEC (None — не видели).
        Спрашивается в момент закрытия, после сверки REST: исполнения к этому времени уже пришли."""
        key, symbol, side = account_key(bot), bot.symbol, bot.side
        close_side = "Sell" if side == "LONG" else "Buy"
        cutoff = time.time() - FILLS_KEEP_SEC
        fills = [(p, q) for t, p, q in self._fills.get((key, symbol, close_side), []) if t >= cutoff]
        qty = sum(q for _, q in fills)
        return sum(p * q for p, q in fills) / qty if qty > 0 else None

    # ---------- события потока ----------

    def handle(self, key: AccountKey, msg: dict) -> None:
        topic, data = msg.get("topic"), msg.get("data") or []
        if topic == "execution":
            now = time.time()
            for r in data:
                if r.get("execType", "Trade") != "Trade" or _num(r.get("closedSize")) <= 0:
                    continue   # открытие/добор и не-сделки (фандинг) цене выхода не нужны
                fk = (key, r.get("symbol"), r.get("side"))
                lst = [f for f in self._fills.get(fk, []) if f[0] >= now - FILLS_KEEP_SEC]
                lst.append((now, _num(r.get("execPrice")), _num(r.get("execQty"))))
                self._fills[fk] = lst
        elif topic == "position":
            for r in data:
                sides = flat_sides(r)
                if not sides:
                    continue
                for engine in list(self._engines().values()):
                    bot, pos = engine.bot, engine.position
                    if (account_key(bot) == key and bot.symbol == r.get("symbol") and bot.side in sides
                            and pos is not None and pos.is_open):
                        logger.info(f"[STREAM] bot={bot.id} {bot.symbol} {bot.side}: на бирже позиции нет — сверка")
                        self._on_flat(engine)

    # ---------- какие счета слушать ----------

    def wanted(self) -> Set[AccountKey]:
        out = set()
        for engine in list(self._engines().values()):
            pos = engine.position
            if pos is not None and pos.is_open and (engine.bot.config or {}).get("bot_type") != "straddle":
                key = account_key(engine.bot)
                if key:
                    out.add(key)
        return out

    async def sync(self) -> None:
        want = self.wanted()
        for key in [k for k in self._tasks if k not in want]:
            self._tasks.pop(key).cancel()
            self._live.discard(key)
            logger.info(f"[STREAM] {key[0]}:{key[1]}: позиций нет — поток закрыт")
        for key in want:
            task = self._tasks.get(key)
            if task and not task.done():
                continue
            protocol = await self._protocol(key)
            if protocol is None:
                continue
            self._tasks[key] = asyncio.create_task(self._run(
                protocol, lambda: None, lambda live, k=key: self._set_live(k, live), f"bot:{key[0]}:{key[1]}",
                on_message=lambda msg, k=key: self.handle(k, msg)))

    def _set_live(self, key: AccountKey, live: bool) -> None:
        (self._live.add if live else self._live.discard)(key)

    async def _protocol(self, key: AccountKey):
        """Фабрика протокола Bybit для счёта (ключ расшифровывается здесь, в trader); нет ключа — None."""
        from app.core.database import AsyncSessionLocal
        from app.core.encryption import decrypt
        from app.models.bybit_account import BybitAccount
        from app.models.cryptorg_account import CryptorgAccount

        model = BybitAccount if key[0] == "bybit" else CryptorgAccount
        async with AsyncSessionLocal() as db:
            acc = await db.get(model, key[1])
        if not acc or not acc.api_key or not acc.api_secret:
            return None   # Cryptorg без ключа Bybit — бирже не видно, остаётся как было
        api_key, api_secret = decrypt(acc.api_key), decrypt(acc.api_secret)
        testnet = bool(getattr(acc, "testnet", False))
        return lambda: private_streams.bybit_protocol(api_key, api_secret, testnet=testnet)

    async def _loop(self) -> None:
        while True:
            try:
                await self.sync()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.error(f"[STREAM] sync: {e}", exc_info=True)
            await asyncio.sleep(SYNC_EVERY_SEC)

    def start(self) -> None:
        if not self._loop_task or self._loop_task.done():
            self._loop_task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._loop_task:
            self._loop_task.cancel()
        for task in self._tasks.values():
            task.cancel()
        self._tasks.clear()
        self._live.clear()


def _engines():
    from app.services.websocket import price_stream_manager
    return price_stream_manager.strategy_engines


def _on_flat(engine) -> None:
    """Пометить движок и сразу разбудить его worker последней ценой — не ждать следующего тика."""
    from app.services.websocket import price_stream_manager
    engine.exchange_reports_flat()
    worker = price_stream_manager.workers.get(engine.bot_id)
    if worker and worker._price is not None:
        worker.push(worker._price)


bot_streams = BotStreams(_engines, _on_flat)
