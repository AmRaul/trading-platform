"""Список монет терминала: разбор ответов Bybit/Bitget, кэш, прошлый список при сбое биржи, избранное."""
import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.application import market_symbols as ms


def test_bybit_only_usdt_perpetuals_in_trading():
    items = [
        {"symbol": "BTCUSDT", "baseCoin": "BTC", "quoteCoin": "USDT", "contractType": "LinearPerpetual", "status": "Trading"},
        {"symbol": "BTCPERP", "baseCoin": "BTC", "quoteCoin": "USDC", "contractType": "LinearPerpetual", "status": "Trading"},
        {"symbol": "BTCUSDT-26DEC26", "baseCoin": "BTC", "quoteCoin": "USDT", "contractType": "LinearFutures", "status": "Trading"},
        {"symbol": "OLDUSDT", "baseCoin": "OLD", "quoteCoin": "USDT", "contractType": "LinearPerpetual", "status": "Closed"},
    ]
    assert ms.parse_bybit_instruments(items) == {"BTCUSDT": "BTC"}


def test_tickers_percent_and_merge_sorted_by_turnover():
    by = ms.parse_bybit_tickers([{"symbol": "BTCUSDT", "lastPrice": "100", "price24hPcnt": "-0.0123", "turnover24h": "5"},
                                 {"symbol": "XRPUSDT", "lastPrice": "0.5", "price24hPcnt": "0.1", "turnover24h": "9"}])
    assert by["BTCUSDT"]["change_24h_pct"] == -1.23
    bg = ms.parse_bitget_tickers([{"symbol": "XRPUSDT", "lastPr": "0.5", "change24h": "0.02", "usdtVolume": "7"}])
    assert bg["XRPUSDT"] == {"last_price": 0.5, "change_24h_pct": 2.0, "turnover_24h": 7.0}
    rows = ms.merge({"BTCUSDT": "BTC", "XRPUSDT": "XRP", "NEWUSDT": "NEW"}, by)
    assert [r["symbol"] for r in rows] == ["XRPUSDT", "BTCUSDT", "NEWUSDT"]
    assert rows[2]["last_price"] is None   # без тикера — монета в списке, цены нет


def test_bitget_only_normal_usdt_perpetuals():
    items = [{"symbol": "XRPUSDT", "baseCoin": "XRP", "quoteCoin": "USDT", "symbolType": "perpetual", "symbolStatus": "normal"},
             {"symbol": "OFFUSDT", "baseCoin": "OFF", "quoteCoin": "USDT", "symbolType": "perpetual", "symbolStatus": "off"}]
    assert ms.parse_bitget_instruments(items) == {"XRPUSDT": "XRP"}


@pytest.fixture
def fresh(monkeypatch):
    monkeypatch.setattr(ms, "_cache", {ex: {"instruments": None, "inst_at": 0.0, "tickers": None, "tick_at": 0.0}
                                       for ex in ms.EXCHANGES})
    calls = {"inst": 0, "tick": 0, "fail": False}

    async def inst(c):
        calls["inst"] += 1
        if calls["fail"]:
            raise RuntimeError("down")
        return {"BTCUSDT": "BTC"}

    async def tick(c):
        calls["tick"] += 1
        if calls["fail"]:
            raise RuntimeError("down")
        return {"BTCUSDT": {"last_price": 100.0, "change_24h_pct": 1.0, "turnover_24h": 5.0}}
    monkeypatch.setattr(ms, "FETCH", {"bybit": (inst, tick), "bitget": (inst, tick)})
    return calls


@pytest.mark.asyncio
async def test_cache_and_stale_on_exchange_failure(fresh):
    r = await ms.symbols("bybit")
    assert r["symbols"][0]["symbol"] == "BTCUSDT" and not r["stale"]
    await ms.symbols("bybit")
    assert fresh == {"inst": 1, "tick": 1, "fail": False}        # кэш — биржу не трогаем
    ms._cache["bybit"]["tick_at"] = time.time() - 60              # цены устарели — только тикеры
    await ms.symbols("bybit")
    assert fresh["inst"] == 1 and fresh["tick"] == 2
    fresh["fail"] = True
    ms._cache["bybit"]["tick_at"] = time.time() - 60
    r = await ms.symbols("bybit")
    assert r["stale"] and r["symbols"][0]["last_price"] == 100.0  # биржа упала — прошлый список
    await ms.symbols("bybit")
    assert fresh["tick"] == 3                                     # и не долбим её на каждый запрос


@pytest.mark.asyncio
async def test_unknown_exchange_rejected():
    from app.api.routes.terminal import symbols
    with pytest.raises(HTTPException) as e:
        await symbols(exchange="cryptorg", current_user=SimpleNamespace(id=1))
    assert e.value.status_code == 404


@pytest.mark.asyncio
async def test_favorites_normalized_deduplicated_and_validated():
    from app.api.routes.terminal import FavoritesIn, save_favorites
    user = SimpleNamespace(id=1, terminal_favorites=None)

    class Db:
        committed = False

        async def get(self, model, id):
            return user

        async def commit(self):
            Db.committed = True
    r = await save_favorites(FavoritesIn(symbols=[" xrpusdt", "BTCUSDT", "XRPUSDT"]), Db(), user)
    assert r["symbols"] == ["XRPUSDT", "BTCUSDT"] and user.terminal_favorites == ["XRPUSDT", "BTCUSDT"] and Db.committed
    with pytest.raises(HTTPException):
        await save_favorites(FavoritesIn(symbols=["BTC/USDT; drop"]), Db(), user)
