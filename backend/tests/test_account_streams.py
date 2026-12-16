"""Личные потоки бирж для терминала: протоколы и менеджер «кто какой счёт смотрит»."""
import asyncio
import base64
import hashlib
import hmac
import json

import pytest

from app.adapters import private_streams as ps
from app.application import account_streams as acs
from app.application import terminal_state_cache


# ---------- протоколы ----------

def test_bybit_login_signed_with_secret_and_bybit_clock(monkeypatch):
    monkeypatch.setattr(ps.bybit_clock, "now_ms", lambda: 1_000_000)
    p = ps.bybit_protocol("KEY", "SECRET")
    op = json.loads(p.login)
    key, expires, sig = op["args"]
    assert op["op"] == "auth" and key == "KEY" and expires == 1_010_000
    assert sig == hmac.new(b"SECRET", b"GET/realtime1010000", hashlib.sha256).hexdigest()
    assert p.url == "wss://stream.bybit.com/v5/private"
    assert ps.bybit_protocol("K", "S", testnet=True).url == "wss://stream-testnet.bybit.com/v5/private"


def test_bybit_messages():
    p = ps.bybit_protocol("K", "S")
    assert p.login_result('{"success":true,"op":"auth"}') is True
    assert p.login_result('{"success":false,"ret_msg":"API key is invalid.","op":"auth"}') is False
    assert p.login_result('{"op":"pong"}') is None
    assert p.is_event('{"topic":"order","data":[{"orderId":"1"}]}')
    assert not p.is_event('{"op":"pong","args":["1"]}')
    assert not p.is_event('{"success":true,"op":"subscribe"}')


def test_bitget_login_signature(monkeypatch):
    monkeypatch.setattr(ps.time, "time", lambda: 1700000000.5)
    p = ps.bitget_protocol("KEY", "SECRET", "PASS")
    arg = json.loads(p.login)["args"][0]
    want = base64.b64encode(hmac.new(b"SECRET", b"1700000000GET/user/verify", hashlib.sha256).digest()).decode()
    assert arg == {"apiKey": "KEY", "passphrase": "PASS", "timestamp": "1700000000", "sign": want}


def test_bitget_messages():
    p = ps.bitget_protocol("K", "S", "P")
    assert p.login_result('{"event":"login","code":0}') is True
    assert p.login_result('{"event":"error","code":30011,"msg":"Invalid ACCESS_KEY"}') is False
    assert p.login_result("pong") is None
    assert p.is_event('{"action":"snapshot","arg":{"channel":"orders"},"data":[]}')
    assert not p.is_event("pong")
    assert not p.is_event('{"event":"subscribe","arg":{"channel":"orders"}}')


# ---------- менеджер ----------

class FakeRunner:
    """Вместо биржи: запоминает колбэки потока, чтобы тест сам слал события и статус."""
    def __init__(self):
        self.started, self.cancelled = [], []

    def __call__(self, key, user_id, on_event, on_live, label):
        rec = {"label": label, "on_event": on_event, "on_live": on_live}
        self.started.append(rec)

        async def forever():
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.cancelled.append(label)
                raise
        return forever()


@pytest.fixture
def setup(monkeypatch):
    monkeypatch.setattr(acs, "DEBOUNCE_SEC", 0.01)
    monkeypatch.setattr(acs, "IDLE_STOP_SEC", 0.05)
    sent = []

    async def notify(ws, msg):
        sent.append((ws, msg))
    runner = FakeRunner()
    return acs.AccountStreams(notify, runner=runner), runner, sent


def _proto():
    return ps.bybit_protocol("K", "S")


async def test_one_stream_per_account_shared_by_screens(setup):
    streams, runner, sent = setup
    await streams.watch("phone", ("bybit", 1), "id1", 1)
    await streams.watch("web", ("bybit", 1), "id1", 1)
    await asyncio.sleep(0)
    assert len(runner.started) == 1
    # каждому сразу — статус потока (ещё не подключён)
    assert [m["live"] for _, m in sent if m["type"] == "account_stream"] == [False, False]


async def test_burst_of_events_becomes_one_notification_and_drops_cache(setup):
    streams, runner, sent = setup
    await streams.watch("phone", ("bybit", 1), "id1", 1)
    await asyncio.sleep(0)
    await terminal_state_cache.get(("bybit", 1), lambda: asyncio.sleep(0, "old"))
    for _ in range(4):   # ордер, исполнение, позиция, баланс одной сделки
        runner.started[0]["on_event"]()
    await asyncio.sleep(0.05)
    changed = [m for _, m in sent if m["type"] == "account_changed"]
    assert changed == [{"type": "account_changed", "exchange": "bybit", "account_id": 1}]
    assert await terminal_state_cache.get(("bybit", 1), lambda: asyncio.sleep(0, "fresh")) == "fresh"


async def test_live_status_broadcast_and_reconnect_triggers_refetch(setup):
    streams, runner, sent = setup
    await streams.watch("phone", ("bybit", 1), "id1", 1)
    await asyncio.sleep(0)
    sent.clear()
    runner.started[0]["on_live"](True)
    await asyncio.sleep(0.05)
    types = [m["type"] for _, m in sent]
    assert {"type": "account_stream", "exchange": "bybit", "account_id": 1, "live": True} in [m for _, m in sent]
    assert "account_changed" in types   # пока потока не было, могло что-то случиться


async def test_stream_stops_after_last_screen_leaves(setup):
    streams, runner, _ = setup
    await streams.watch("phone", ("bybit", 1), "id1", 1)
    await streams.watch("web", ("bybit", 1), "id1", 1)
    await asyncio.sleep(0)
    streams.unwatch_all("phone")
    await asyncio.sleep(0.1)
    assert runner.cancelled == []          # сайт ещё смотрит
    streams.unwatch_all("web")
    await asyncio.sleep(0.1)
    assert runner.cancelled == ["bybit:1"]


async def test_coming_back_within_grace_keeps_stream(setup):
    streams, runner, _ = setup
    await streams.watch("phone", ("bybit", 1), "id1", 1)
    await asyncio.sleep(0)
    streams.unwatch_all("phone")
    await streams.watch("phone", ("bybit", 1), "id1", 1)   # переключил экран и вернулся
    await asyncio.sleep(0.1)
    assert runner.cancelled == [] and len(runner.started) == 1


async def test_new_key_restarts_stream(setup):
    streams, runner, _ = setup
    await streams.watch("phone", ("bybit", 1), "old-key", 1)
    await asyncio.sleep(0)
    await streams.watch("phone", ("bybit", 1), "new-key", 1)
    await asyncio.sleep(0)
    assert len(runner.started) == 2 and runner.cancelled == ["bybit:1"]


async def test_watch_limit_counts_per_connection(setup):
    streams, _, _ = setup
    for i in range(3):
        await streams.watch("phone", ("bybit", i), f"id{i}", 1)
    assert streams.watched_by("phone") == 3 and streams.watched_by("web") == 0
    await streams.close_all()


# ---------- общий цикл: отказ во входе не долбит биржу ----------

async def test_run_waits_long_after_login_refused(monkeypatch):
    lives, sleeps = [], []

    class FakeWS:
        async def send(self, m): pass
        async def recv(self): return '{"success":false,"ret_msg":"API key is invalid.","op":"auth"}'
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False

    monkeypatch.setattr(ps, "connect", lambda *a, **k: FakeWS())

    async def fake_sleep(sec):
        sleeps.append(sec)
        raise asyncio.CancelledError()
    monkeypatch.setattr(ps.asyncio, "sleep", fake_sleep)
    with pytest.raises(asyncio.CancelledError):
        await ps.run(_proto, lambda: None, lives.append, "bybit:1")
    assert lives == [False] and sleeps == [ps.AUTH_RETRY_SEC]


# ---------- /api/ws: только свой счёт ----------

async def test_watch_account_only_own_and_valid(monkeypatch):
    from types import SimpleNamespace
    from fastapi import HTTPException
    from app.api.routes import terminal, websocket as wsroute

    owned = SimpleNamespace(id=3, api_key="enc-k", api_secret="enc-s", testnet=False)

    async def fake_account(db, user, exchange, account_id):
        if user.id != 1 or account_id != 3:
            raise HTTPException(status_code=404, detail="Аккаунт не найден")
        return owned
    monkeypatch.setattr(terminal, "_account", fake_account)
    watched = []

    async def fake_watch(ws, key, ident, user_id):
        watched.append((ws, key, ident, user_id))
    monkeypatch.setattr(wsroute.account_streams, "watch", fake_watch)
    me, stranger = SimpleNamespace(id=1), SimpleNamespace(id=2)

    for bad in ({"exchange": "binance", "account_id": 3}, {"exchange": "bybit", "account_id": "3"},
                {"exchange": "bybit", "account_id": True}, {"exchange": "bybit"}):
        await wsroute.watch_account(bad, "ws", me)
    await wsroute.watch_account({"exchange": "bybit", "account_id": 3}, "ws", stranger)   # чужой счёт
    await wsroute.watch_account({"exchange": "bybit", "account_id": 4}, "ws", me)         # нет такого
    assert watched == []
    await wsroute.watch_account({"exchange": "bybit", "account_id": 3}, "ws", me)
    # ключи не расшифровываются: ident — шифртекст, поток держит шлюз
    assert watched == [("ws", ("bybit", 3), ("enc-k", "enc-s", None, False), 1)]


async def test_cryptorg_without_read_key_has_no_stream():
    from types import SimpleNamespace
    from app.api.routes import websocket as wsroute
    assert wsroute.stream_source("cryptorg", SimpleNamespace(api_key=None, api_secret=None)) is None
