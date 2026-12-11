from app.domain.screener import analyze, regime


def _candles(n=35, size_pct=1.0, price=100.0):
    return [{"high": price * (1 + size_pct / 100), "low": price, "close": price} for _ in range(n)]


TICKER = {"symbol": "XUSDT", "lastPrice": "90", "highPrice24h": "100", "lowPrice24h": "50", "turnover24h": "1000000",
          "price24hPcnt": "0.25", "openInterestValue": "500000", "fundingRate": "0.0001"}


def test_regime_matrix():
    assert regime(20, 85) == "PUMPING"
    assert regime(20, 10) == "DUMPING"
    assert regime(20, 50) == "TURNING"
    assert regime(20, 35) is None
    assert regime(3, 90) == "COOLING"
    assert regime(8, 90) is None
    assert regime(None, 50) is None


def test_analyze_uses_turnover_share_and_range():
    r = analyze(TICKER, _candles(size_pct=1.0), turnover_1h=200_000)
    assert r["vol_1h_pct"] == 20.0 and r["range_pct"] == 80.0 and r["regime"] == "PUMPING"
    assert r["avg_candle_pct"] == 1.0 and r["change_24h_pct"] == 25.0


def test_analyze_skips_quiet_and_uses_latest_minutes():
    assert analyze(TICKER, _candles(size_pct=0.2), 1) is None
    # старые 15 минут волатильные, последние 20 тихие — монета тихая
    candles = _candles(15, size_pct=5) + _candles(20, size_pct=0.1)
    assert analyze(TICKER, candles, 1) is None
    assert analyze(TICKER, _candles(20, size_pct=0.1) + _candles(15, size_pct=5) + _candles(5, size_pct=5), 1)


def test_no_hour_data():
    r = analyze(TICKER, _candles(), turnover_1h=None)
    assert r["vol_1h_pct"] is None and r["regime"] is None


def test_hour_turnover_from_minutes():
    from app.application.screener import hour_turnover
    now = 10 * 3_600_000 + 20 * 60_000  # 10:20
    rows = [[str(9 * 3_600_000 + i * 60_000), 0, 0, 0, 0, 0, "2"] for i in range(60)]  # 09:00–09:59
    rows += [[str(10 * 3_600_000 + i * 60_000), 0, 0, 0, 0, 0, "100"] for i in range(20)]  # текущий час
    assert hour_turnover(rows, now) == 120
    assert hour_turnover(rows[30:], now) is None  # прошлый час неполный


# ---------- скан: прошлый результат сразу, свежий в фоне, пауза при ограничении Bybit ----------
import asyncio  # noqa: E402
import time  # noqa: E402

import pytest  # noqa: E402

from app.application import screener as sc  # noqa: E402


@pytest.fixture
def fresh_state(monkeypatch):
    monkeypatch.setattr(sc, "_cache", {"at": 0.0, "data": None})
    monkeypatch.setattr(sc, "_state", {"task": None, "pause_until": 0.0})
    monkeypatch.setattr(sc, "_lock", asyncio.Lock())


@pytest.mark.asyncio
async def test_first_request_waits_then_stale_served_while_refreshing(fresh_state, monkeypatch):
    calls = []

    async def scan_now():
        calls.append(1)
        await asyncio.sleep(0.05)
        return {"scanned_at_ms": len(calls), "rows": [], "universe": 0}
    monkeypatch.setattr(sc, "_scan_now", scan_now)

    first = await sc.scan()                       # данных нет — ждём скан
    assert first["scanned_at_ms"] == 1 and not first["stale"]
    assert (await sc.scan())["scanned_at_ms"] == 1 and len(calls) == 1   # кэш свежий — Bybit не трогаем

    sc._cache["at"] = time.time() - sc.SCAN_TTL_SEC - 1   # кэш устарел
    t0 = time.monotonic()
    r = await sc.scan()
    assert time.monotonic() - t0 < 0.03           # ответ сразу, без ожидания скана
    assert r["scanned_at_ms"] == 1 and r["stale"] and r["refreshing"]
    await sc.scan()                                # второй запрос не запускает второй скан
    await sc._state["task"]
    assert len(calls) == 2 and (await sc.scan())["scanned_at_ms"] == 2


@pytest.mark.asyncio
async def test_rate_limit_pauses_screener_and_keeps_old_data(fresh_state, monkeypatch):
    sc._cache.update(at=time.time() - 999, data={"scanned_at_ms": 7, "rows": [], "universe": 0})

    class Http:
        def get_tickers(self, **kw):
            return {"retCode": 10006, "retMsg": "Too many visits!"}
    monkeypatch.setattr(sc.bybit_client, "http_client", Http(), raising=False)

    r = await sc.scan()
    assert r["scanned_at_ms"] == 7 and r["stale"]
    await sc._state["task"]
    assert sc._state["pause_until"] > time.time() + sc.BACKOFF_SEC - 5
    # пока пауза — новых сканов нет
    await sc.scan()
    assert sc._state["task"].done()
