"""
Интеграция: разделение trader / API на настоящем Redis (этапы 1–2).
Статус trader через ключ, события через канал, команды через Redis Stream: полный круг,
протухание входа, команда без ответа, дочитывание незавершённых команд после рестарта trader.

Запуск (CI — job «Integration · backend»): python integration/trader_split.py
Нужен REDIS_URL (DATABASE_URL и SECRET_KEY — для импорта настроек).
"""
import asyncio
import json
import time

from app.core.config import settings
from app.core.redis import close_redis, get_redis, init_redis
from app.services import trader_commands as tc
from app.services import trader_status as ts


def ok(cond, msg):
    print(("OK  " if cond else "FAIL") + " " + msg)
    if not cond:
        raise SystemExit(1)


async def main():
    await init_redis()
    r = await get_redis()
    await r.delete(tc.STREAM, ts.STATUS_KEY)

    # --- статус: trader кладёт, api читает
    settings.ROLE = "trader"
    await ts.status_publisher.publish_once()
    settings.ROLE = "api"
    st = await ts.current_status()
    ok(st.alive and st.ts_ms > 0, "api видит живой trader по снимку в Redis")
    ok(0 < await r.ttl(ts.STATUS_KEY) <= ts.STATUS_TTL_SEC, "у снимка есть TTL — упавший trader исчезнет сам")

    # --- события: trader публикует, relay получает
    got = []
    relay = ts.EventRelay()
    relay.handle = lambda raw: _append(got, raw)
    relay.start()
    await asyncio.sleep(0.3)
    settings.ROLE = "trader"
    await ts.publish_event("position_opened", {"bot_id": 1, "price": 2.5})
    for _ in range(50):
        if got:
            break
        await asyncio.sleep(0.05)
    await relay.stop()
    ok(got and json.loads(got[0]) == {"type": "position_opened", "data": {"bot_id": 1, "price": 2.5}},
       "событие trader дошло до API через канал")

    # --- команды
    calls = []

    async def h(bot_id, args):
        calls.append((bot_id, args))
        return {"success": True, "bot": bot_id}
    tc.HANDLERS = {"entry": h, "close": h}

    # незавершённая команда прошлого trader: доставлена, но не подтверждена
    settings.ROLE = "api"
    await tc.send("close", 7, {"from": "old"}, wait=False)
    try:
        await r.xgroup_create(tc.STREAM, tc.GROUP, id="0", mkstream=True)
    except Exception:
        pass
    await r.xreadgroup(tc.GROUP, tc.CONSUMER, {tc.STREAM: ">"}, count=10)  # trader «упал» до xack
    # протухший вход в очереди
    now = int(time.time() * 1000)
    await r.xadd(tc.STREAM, {"id": "old-entry", "type": "entry", "bot_id": "8", "args": "{}",
                             "created_ms": str(now - 60_000), "expires_ms": str(now - 1), "reply": "1"})

    tc.command_consumer.start()
    for _ in range(100):
        if calls:
            break
        await asyncio.sleep(0.05)
    ok(calls[:1] == [(7, {"from": "old"})], "после рестарта trader дочитал неподтверждённое закрытие")
    expired = await r.blpop(tc.REPLY_KEY.format(id="old-entry"), timeout=5)
    ok(expired and json.loads(expired[1]).get("expired") is True and (8, {}) not in calls,
       "протухший вход не выполнен, ответ «протух»")

    res = await tc.send("entry", 5, {"account_balance": 0})
    ok(res == {"success": True, "bot": 5}, f"вход через Stream: ответ trader {res}")
    await asyncio.sleep(0.2)
    pending = await r.xpending(tc.STREAM, tc.GROUP)
    ok(pending["pending"] == 0, "все команды подтверждены (xack)")
    await tc.command_consumer.stop()

    # --- ровно один trader
    from app.services import trader_lock as tl
    await r.delete(tl.KEY)
    lost = []
    a, b = tl.TraderLock(on_lost=lambda: lost.append("a")), tl.TraderLock(on_lost=lambda: lost.append("b"))
    await a.acquire()
    ok(await r.get(tl.KEY) == a.token and 0 < await r.pttl(tl.KEY) <= tl.LEASE_MS, "первый trader взял аренду с TTL")
    ok(not await b.try_acquire(), "второй trader не получает аренду, пока она занята")
    ok(await a.renew_once(), "держатель продлевает аренду")
    tl.RENEW_EVERY_SEC = 0.05  # чтобы проверка потери аренды не ждала 5 с
    waiter = asyncio.create_task(b.acquire())
    await asyncio.sleep(0.3)
    ok(not waiter.done(), "второй trader ждёт")
    await a.release()
    await asyncio.wait_for(waiter, timeout=tl.WAIT_EVERY_SEC + 3)
    ok(await r.get(tl.KEY) == b.token, "после штатной остановки первого аренду сразу берёт второй")
    ok(not await a.renew_once(), "старый держатель не может продлить чужую аренду")
    # аренду забрали (например, истекла, пока процесс висел) — держатель останавливается
    await r.set(tl.KEY, "someone-else", px=tl.LEASE_MS)
    await asyncio.sleep(0.3)
    ok(lost == ["b"], "держатель, у которого забрали аренду, останавливает торговлю")
    await b.release()
    ok(await r.get(tl.KEY) == "someone-else", "release не удаляет чужую аренду")
    await r.delete(tl.KEY)

    await r.delete(tc.STREAM, ts.STATUS_KEY)
    await close_redis()


async def _append(lst, raw):
    lst.append(raw)


asyncio.run(main())
