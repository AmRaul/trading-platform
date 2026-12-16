"""Наплыв входов: N одновременных входов по паролю, время ответа (bcrypt ~0,2 с на вход)."""
import asyncio
import sys
import time

import httpx

BASE, N = sys.argv[1], int(sys.argv[2])


async def main():
    async with httpx.AsyncClient(base_url=BASE, timeout=120) as c:
        async def one(i):
            t0 = time.perf_counter()
            r = await c.post("/api/auth/login", json={"username": f"load{i}", "password": "LoadTest#2026"})
            return time.perf_counter() - t0, r.status_code
        t0 = time.perf_counter()
        res = await asyncio.gather(*(one(i) for i in range(1, N + 1)))
        lat = sorted(x for x, _ in res)
        print(f"{N} входов разом: все за {time.perf_counter() - t0:.1f} с, медиана {lat[len(lat) // 2]:.1f} с, "
              f"худший {lat[-1]:.1f} с, ошибок {sum(1 for _, s in res if s != 200)}")

asyncio.run(main())
