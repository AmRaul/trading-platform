"""CVD (Binance) и крупные сделки (Bybit) для графика терминала."""
import httpx
import pandas as pd
import pytest

from app.adapters import binance_flow
from app.application.big_trades import group, top_per_bar
from app.domain.indicators.standard import compute


def test_group_glues_fills_of_one_order():
    trades = [{"T": 1000, "S": "Buy", "v": "1", "p": "100"}, {"T": 1000, "S": "Buy", "v": "1", "p": "102"},
              {"T": 1000, "S": "Sell", "v": "2", "p": "99"}, {"T": 1001, "S": "Buy", "v": "1", "p": "103"}]
    g = {(x["t"], x["b"]): x for x in group(trades)}
    assert g[(1000, True)]["u"] == pytest.approx(202) and g[(1000, True)]["p"] == pytest.approx(101)
    assert g[(1000, False)]["u"] == pytest.approx(198)
    assert len(g) == 3


def test_top_per_bar_keeps_largest_per_side():
    xs = [{"t": 60_000 + i, "u": u, "b": True, "p": 1} for i, u in enumerate([5, 1, 9, 7])]
    xs.append({"t": 60_100, "u": 2, "b": False, "p": 1})
    out = top_per_bar(xs, 60_000, n=2)
    assert sorted(x["u"] for x in out if x["b"]) == [7, 9]
    assert [x["u"] for x in out if not x["b"]] == [2]


def test_cvd_accumulates_buy_minus_sell():
    rows = [{"timestamp": 1, "open": 3, "high": 1}, {"timestamp": 2, "open": 1, "high": 4}]
    assert [p["value"] for p in binance_flow.cvd(rows)] == [2, -1]


@pytest.mark.asyncio
async def test_taker_klines_parse_and_unknown_symbol():
    def handler(req):
        if req.url.params["symbol"] == "NOPEUSDT":
            return httpx.Response(400, json={"code": -1121})
        k = [60_000, "1", "1", "1", "1", "10", 0, "0", 5, "6", "0", "0"]
        return httpx.Response(200, json=[k])
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        rows = await binance_flow.taker_klines("BTCUSDT", "1", 0, 120_000, client=c)
        assert rows == [{"timestamp": 60_000, "open": 6.0, "high": 4.0, "low": 0.0, "close": 0.0, "volume": 10.0}]
        assert await binance_flow.taker_klines("NOPEUSDT", "1", 0, 120_000, client=c) == []


def test_compute_skips_flow_items():
    df = pd.DataFrame({"timestamp": [0, 60_000], "open": [1, 1], "high": [1, 1], "low": [1, 1],
                       "close": [1, 1], "volume": [1, 1]})
    assert compute(df, "cvd,big") == []
