"""Нагрузка как от людей с открытым терминалом. Ступени: N одновременных пользователей, на каждой — 60 с замера.

Пользователь: вход → WebSocket (auth, слежение за счётом, цена BTC) → в цикле:
  /state счёта каждые 5 с (худший случай — личный поток не подключён), список ботов каждые 10 с,
  портфель бирж каждые 30 с. Свечи не грузим: они идут на Bybit, а не в наш сервер.

python loadtest/run.py [http://127.0.0.1:18000] [10,50,100,200,500]
"""
import asyncio
import json
import os
import random
import statistics
import subprocess
import sys
import time
from collections import defaultdict

import httpx
import websockets

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:18000"
STEPS = [int(x) for x in (sys.argv[2] if len(sys.argv) > 2 else "10,50,100,200,500").split(",")]
HOLD_SEC = 60
RAMP_GAP_SEC = 0.1   # 10 входов в секунду: наплыв входов проверяется отдельно (login_burst.py)
PASSWORD = "LoadTest#2026"
OFFSET = int(os.environ.get("OFFSET", "0"))     # несколько процессов генератора: у каждого свои пользователи
DOCKER_STATS = os.environ.get("DOCKER_STATS", "1") == "1"

stats = defaultdict(list)     # имя → [(время ответа, ok)]
ws_events = defaultdict(int)


def record(name, t0, ok):
    stats[name].append((time.perf_counter() - t0, ok))


async def req(client, name, method, url, token=None, **kw):
    t0 = time.perf_counter()
    try:
        r = await client.request(method, url, headers={"Authorization": f"Bearer {token}"} if token else None,
                                 timeout=30, **kw)
        record(name, t0, r.status_code < 400)
        return r
    except Exception:
        record(name, t0, False)
        return None


async def every(sec, fn):
    await asyncio.sleep(random.uniform(0, sec))    # люди не нажимают одновременно
    while True:
        await fn()
        await asyncio.sleep(sec)


async def user(i, client):
    r = await req(client, "login", "POST", "/api/auth/login", json={"username": f"load{OFFSET + i}", "password": PASSWORD})
    if not r or r.status_code != 200:
        return
    token = r.json()["access_token"]
    r = await req(client, "accounts", "GET", "/api/bybit-accounts/", token)
    acc = r.json()[0]["id"] if r and r.status_code == 200 and r.json() else None

    async def ws_loop():
        while True:
            try:
                async with websockets.connect(BASE.replace("http", "ws") + "/api/ws", open_timeout=30) as ws:
                    t0 = time.perf_counter()
                    await ws.send(json.dumps({"type": "auth", "token": token}))
                    while json.loads(await ws.recv()).get("type") != "authenticated":
                        pass
                    record("ws_connect", t0, True)
                    if acc:
                        await ws.send(json.dumps({"type": "watch_account", "exchange": "bybit", "account_id": acc}))
                    await ws.send(json.dumps({"type": "subscribe_price", "symbol": "BTCUSDT"}))
                    async for m in ws:
                        ws_events[json.loads(m).get("type")] += 1
            except asyncio.CancelledError:
                raise
            except Exception:
                stats["ws_connect"].append((0, False))
                await asyncio.sleep(2)

    jobs = [ws_loop(),
            every(10, lambda: req(client, "bots", "GET", "/api/bots", token)),
            every(30, lambda: req(client, "portfolio", "GET", "/api/portfolio/exchanges", token))]
    if acc:
        jobs.append(every(5, lambda: req(client, "state", "GET", f"/api/terminal/bybit/{acc}/state", token)))
    await asyncio.gather(*jobs)


def docker_stats():
    out = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}"],
                         capture_output=True, text=True).stdout
    return {l.split("\t")[0].replace("kandle-load-", "").rsplit("-", 1)[0]: l.split("\t")[1:]
            for l in out.strip().splitlines() if l.startswith("kandle-load-")}


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(len(xs) * p))] if xs else 0


async def main():
    limits = httpx.Limits(max_connections=2000, max_keepalive_connections=2000)
    async with httpx.AsyncClient(base_url=BASE, limits=limits) as client:
        tasks, results = [], []
        for n in STEPS:
            while len(tasks) < n:
                tasks.append(asyncio.create_task(user(len(tasks) + 1, client)))
                await asyncio.sleep(RAMP_GAP_SEC)
            await asyncio.sleep(20)                      # разгон ступени не считаем
            stats.clear()
            ws_events.clear()
            cpu = []
            t_end = time.time() + HOLD_SEC
            while time.time() < t_end:
                if DOCKER_STATS:
                    cpu.append(await asyncio.to_thread(docker_stats))
                await asyncio.sleep(5)
            row = {"users": n, "endpoints": {}, "ws_events": dict(ws_events), "containers": {}}
            for name, xs in sorted(stats.items()):
                lat = [x for x, ok in xs if ok]
                row["endpoints"][name] = {"n": len(xs), "err%": round(100 * (1 - len(lat) / len(xs)), 1),
                                          "p50": round(statistics.median(lat) * 1000) if lat else None,
                                          "p95": round(pct(lat, 0.95) * 1000) if lat else None}
            for c in (cpu[0] if cpu else {}):
                vals = [float(s[c][0].rstrip("%")) for s in cpu if c in s]
                row["containers"][c] = {"cpu_avg%": round(sum(vals) / len(vals)), "cpu_max%": round(max(vals)),
                                        "mem": cpu[-1][c][1].split(" / ")[0]}
            results.append(row)
            print(json.dumps(row, ensure_ascii=False), flush=True)
        for t in tasks:
            t.cancel()
    json.dump(results, open(sys.argv[3] if len(sys.argv) > 3 else "/dev/null", "w"), ensure_ascii=False, indent=1)


asyncio.run(main())
