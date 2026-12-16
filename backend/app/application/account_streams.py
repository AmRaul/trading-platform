"""Кто какой счёт смотрит в терминале — и один личный поток биржи на счёт, пока его смотрят.

Терминал (сайт, приложение) шлёт по /api/ws {"type": "watch_account", exchange, account_id}.
Пока хоть одно подключение смотрит счёт, держим его поток (adapters/private_streams).
Событие биржи → сбрасываем кэш /state и шлём смотрящим {"type": "account_changed", ...};
терминал сразу перечитывает /state. Пачку событий одной сделки (ордер, исполнение, позиция,
баланс) склеиваем за DEBOUNCE_SEC в одно уведомление.

{"type": "account_stream", ..., "live": true|false} — жив ли поток: пока жив, терминал опрашивает
/state редко (запасной путь), иначе — как раньше, часто.
Все смотрящие ушли — поток закрывается через IDLE_STOP_SEC (переключение экрана его не рвёт).
Только процесс api: trader и боты этим не пользуются. Сам поток (с ключом) держит шлюз бирж
(gateway/streams.run_remote); в роли all — прямо в процессе (run_local).
"""
import asyncio
import logging
from typing import Any, Awaitable, Callable, Dict, Hashable, Optional, Set, Tuple

from app.application import terminal_state_cache

logger = logging.getLogger(__name__)

DEBOUNCE_SEC = 0.3
IDLE_STOP_SEC = 60
MAX_WATCHED_PER_CONNECTION = 5

Key = Tuple[str, int]                       # (exchange, account_id)
Notify = Callable[[Any, dict], Awaitable[None]]   # (websocket, сообщение)


def _default_runner():
    from app.gateway import client, streams
    return streams.run_remote if client.remote() else streams.run_local


class _Stream:
    def __init__(self, key: Key, ident: Hashable):
        self.key, self.ident = key, ident
        self.listeners: Set[Any] = set()
        self.live = False
        self.task: Optional[asyncio.Task] = None
        self.stop_timer: Optional[asyncio.TimerHandle] = None
        self.pending = False


class AccountStreams:
    def __init__(self, notify: Notify, runner=None):
        self._notify = notify
        self._run = runner or _default_runner()
        self._streams: Dict[Key, _Stream] = {}

    # ---------- подписки ----------

    def watched_by(self, ws) -> int:
        return sum(1 for s in self._streams.values() if ws in s.listeners)

    async def watch(self, ws, key: Key, ident: Hashable, user_id: int) -> None:
        """ident — что-то, что меняется вместе с ключом (зашифрованные ключ и секрет): ключ сменили —
        поток перезапускается с новым."""
        s = self._streams.get(key)
        if s and s.ident != ident:
            self._stop(s)
            s = None
        if s is None:
            s = _Stream(key, ident)
            self._streams[key] = s
            label = f"{key[0]}:{key[1]}"
            s.task = asyncio.create_task(self._run(key, user_id, lambda: self._on_event(s),
                                                   lambda live: self._on_live(s, live), label))
        if s.stop_timer:
            s.stop_timer.cancel()
            s.stop_timer = None
        s.listeners.add(ws)
        await self._send(ws, self._status(s))

    def unwatch(self, ws, key: Key) -> None:
        s = self._streams.get(key)
        if s and ws in s.listeners:
            s.listeners.discard(ws)
            self._maybe_schedule_stop(s)

    def unwatch_all(self, ws) -> None:
        for key in list(self._streams):
            self.unwatch(ws, key)

    async def close_all(self) -> None:
        for s in list(self._streams.values()):
            self._stop(s)

    # ---------- внутренности ----------

    def _maybe_schedule_stop(self, s: _Stream) -> None:
        if s.listeners or s.stop_timer:
            return
        s.stop_timer = asyncio.get_running_loop().call_later(IDLE_STOP_SEC, self._stop_if_idle, s)

    def _stop_if_idle(self, s: _Stream) -> None:
        s.stop_timer = None
        if not s.listeners and self._streams.get(s.key) is s:
            self._stop(s)

    def _stop(self, s: _Stream) -> None:
        if s.stop_timer:
            s.stop_timer.cancel()
        if s.task:
            s.task.cancel()
        if self._streams.get(s.key) is s:
            del self._streams[s.key]

    def _status(self, s: _Stream) -> dict:
        return {"type": "account_stream", "exchange": s.key[0], "account_id": s.key[1], "live": s.live}

    def _on_event(self, s: _Stream) -> None:
        if s.pending:
            return
        s.pending = True
        asyncio.get_running_loop().call_later(DEBOUNCE_SEC, lambda: asyncio.ensure_future(self._fire(s)))

    async def _fire(self, s: _Stream) -> None:
        s.pending = False
        terminal_state_cache.drop(s.key)
        msg = {"type": "account_changed", "exchange": s.key[0], "account_id": s.key[1]}
        for ws in list(s.listeners):
            await self._send(ws, msg)

    def _on_live(self, s: _Stream, live: bool) -> None:
        if live == s.live:
            return
        s.live = live
        asyncio.ensure_future(self._broadcast(s, self._status(s)))
        if live:
            self._on_event(s)   # пока потока не было, могло что-то случиться — перечитать

    async def _broadcast(self, s: _Stream, msg: dict) -> None:
        for ws in list(s.listeners):
            await self._send(ws, msg)

    async def _send(self, ws, msg: dict) -> None:
        try:
            await self._notify(ws, msg)
        except Exception as e:   # закрытое подключение — его уберёт disconnect
            logger.debug("account stream notify failed: %s", e)
