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
