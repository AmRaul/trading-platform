"""Поправка часов для подписанных запросов Bybit.

Bybit отклоняет запрос (ErrCode 10002), если его метка времени опережает часы Bybit
больше чем на 1 с или отстаёт больше чем на recv_window. На VPS часы уходят (у нас
спешили на ~4 с) — и ни проверка ключа, ни подтверждение ордеров Cryptorg не работали.

pybit берёт метку из pybit._helpers.generate_timestamp(). Подменяем её: локальное
время + поправка до часов Bybit (замер по публичному /v5/market/time при старте
и раз в RESYNC_SEC) − небольшой запас, чтобы метка никогда не оказалась «из будущего».
Синхронизация NTP на сервере всё равно полезна — это страховка, а не замена.

Замер — несколько запросов по одному уже открытому соединению, берётся самый быстрый: в первый
запрос входит TLS-рукопожатие, и время Bybit оказывается не в середине замера, а ближе к концу —
поправка уходила вперёд на секунды (23.12: метки «из будущего», все подписанные запросы — 10002).

Отказ 10002 сам говорит, насколько метка разошлась: req_timestamp[…], server_timestamp[…] —
по нему поправка чинится сразу (correct_from_error), не дожидаясь следующего замера.
"""
import asyncio
import http.client
import json
import logging
import re
import time
from typing import Callable, List, Optional
from app.core.exchange_pool import run_exchange

logger = logging.getLogger(__name__)

TIME_URL = "https://api.bybit.com/v5/market/time"
RESYNC_SEC = 600
# Метка ставится на столько раньше часов Bybit: опережение больше 1 с — отказ,
# отставание до recv_window (5 с у pybit) — норма
SAFETY_MS = 500
WARN_DRIFT_MS = 1000

SAMPLES = 4
MAX_RTT_MS = 1500   # замер дольше — время Bybit в нём слишком неточно, поправку не трогаем
CORRECT_EVERY_SEC = 3   # одна поправка по отказам за раз: параллельные отказы несут одну и ту же ошибку

offset_ms = 0  # часы Bybit − локальные часы
last_sync: Optional[float] = None
last_correct: float = 0.0


def now_ms() -> int:
    return int(time.time() * 1000) + offset_ms - SAFETY_MS


def _server_ms(body: dict) -> Optional[float]:
    result = body.get("result") or {}
    if result.get("timeNano"):
        return int(result["timeNano"]) / 1e6
    if body.get("time"):
        return float(body["time"])
    return None


def _fetch_samples(n: int) -> List[tuple]:
    """n запросов времени по одному соединению: [(t0, t1, ответ)]. Первый (с рукопожатием) — тоже,
    measure выберет самый быстрый."""
    conn = http.client.HTTPSConnection("api.bybit.com", timeout=5)
    out = []
    try:
        for _ in range(n):
            t0 = time.time() * 1000
            conn.request("GET", "/v5/market/time")
            body = json.loads(conn.getresponse().read())
            out.append((t0, time.time() * 1000, body))
    finally:
        conn.close()
    return out


def measure(fetch: Optional[Callable[[], dict]] = None) -> Optional[int]:
    """Поправка в мс: середина самого быстрого замера против времени Bybit, или None.
    fetch — один ответ (тесты); без него — SAMPLES запросов по одному соединению."""
    try:
        if fetch is not None:
            t0 = time.time() * 1000
            body = fetch()
            samples = [(t0, time.time() * 1000, body)]
        else:
            samples = _fetch_samples(SAMPLES)
    except Exception as e:
        logger.warning(f"[BybitClock] нет времени Bybit: {e}")
        return None
    best = None
    for t0, t1, body in samples:
        server = _server_ms(body)
        if server is not None and (best is None or t1 - t0 < best[0]):
            best = (t1 - t0, int(server - (t0 + t1) / 2))
    if best is None:
        return None
    if best[0] > MAX_RTT_MS:
        logger.warning(f"[BybitClock] замер {best[0]:.0f} мс — слишком долго, поправка прежняя")
        return None
    return best[1]


def sync(fetch: Optional[Callable[[], dict]] = None) -> Optional[int]:
    """Замерить и применить поправку. Блокирующий вызов — из потока или при старте."""
    global offset_ms, last_sync
    measured = measure(fetch)
    if measured is None:
        return None
    offset_ms, last_sync = measured, time.time()
    if abs(offset_ms) >= WARN_DRIFT_MS:
        logger.warning(f"[BybitClock] часы сервера расходятся с Bybit на {-offset_ms / 1000:+.1f} с — "
                       f"поправка применена; стоит включить синхронизацию времени (chrony/NTP)")
    return offset_ms


_ERR_RE = re.compile(r"req_timestamp\[(\d+)\].*?server_timestamp\[(\d+)\]")


def correct_from_error(message: str) -> bool:
    """Отказ 10002 → поправка по его же числам: метка должна была быть на (server − req) мс другой.
    True — поправили (или только что поправили по такому же отказу) — запрос стоит повторить."""
    global offset_ms, last_correct
    m = _ERR_RE.search(message or "")
    if not m:
        return False
    if time.time() - last_correct < CORRECT_EVERY_SEC:
        return True
    req, server = int(m.group(1)), int(m.group(2))
    offset_ms += server - req
    last_correct = time.time()
    logger.warning(f"[BybitClock] Bybit отклонил метку на {(req - server) / 1000:+.1f} с — поправка {offset_ms} мс")
    return True


def install() -> None:
    """Подменить генератор метки pybit (один раз; повторный вызов безопасен)."""
    from pybit import _helpers
    if getattr(_helpers.generate_timestamp, "_kandle_clock", False):
        return
    now_ms._kandle_clock = True  # type: ignore[attr-defined]
    _helpers.generate_timestamp = now_ms


async def resync_loop() -> None:
    while True:
        await run_exchange(sync)
        await asyncio.sleep(RESYNC_SEC)
