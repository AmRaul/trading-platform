"""Балансы кошелька по сетям: разбор ответов RPC, цены, сбой одной сети."""
import asyncio
import json

import httpx
import pytest

from app.services import wallet_balances as wb

ADDR = "0xd8dA6BF26964aF9D7eEd9e03E53415D37aA96045"


def test_normalize_address():
    assert wb.normalize_address(" " + ADDR + " ") == ADDR.lower()
    for bad in ("", "0x123", ADDR[2:], ADDR + "0", "0x" + "g" * 40):
        with pytest.raises(ValueError):
            wb.normalize_address(bad)


def test_units_and_call_data():
    assert wb.from_units("0x", 6) == 0.0
    assert wb.from_units(None, 18) == 0.0
    assert wb.from_units(hex(1_500_000), 6) == 1.5
    assert wb.from_units(hex(2 * 10 ** 18), 18) == 2.0
    data = wb.balance_of_data(ADDR.lower())
    assert data.startswith("0x70a08231") and len(data) == 10 + 64 and data.endswith(ADDR[2:].lower())


def _transport(fail_chain=None, prices=None):
    """Нативная монета = 1.0 на всех сетях, каждый стейбл = 10; сеть fail_chain отвечает 500."""
    rpc_of = {c.rpc: c for c in wb.CHAINS}
    prices = {"ETHUSDT": "3000", "BNBUSDT": "600", "POLUSDT": "0.5"} if prices is None else prices

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.bybit.com":
            return httpx.Response(200, json={"result": {"list": [{"symbol": s, "lastPrice": p} for s, p in prices.items()]}})
        chain = rpc_of[str(request.url)]
        if chain.key == fail_chain:
            return httpx.Response(500)
        body = json.loads(request.content)
        if body["method"] == "eth_getBalance":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": hex(10 ** 18)})
        token = next(t for t in chain.tokens if t.address == body["params"][0]["to"])
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": hex(10 * 10 ** token.decimals)})

    return httpx.MockTransport(handler)


def _run(transport):
    wb._cache.clear()

    async def go():
        async with httpx.AsyncClient(transport=transport) as c:
            return await wb.wallet_balances(ADDR, c)
    return asyncio.run(go())


def test_all_chains_priced():
    r = _run(_transport())
    assert r["errors"] == []
    by = {c["chain"]: c for c in r["chains"]}
    assert by["ethereum"]["usdt"] == 3000 + 20
    assert by["bsc"]["usdt"] == 600 + 20          # 18 знаков у стейблов BSC учтены
    assert by["polygon"]["usdt"] == 0.5 + 20
    assert r["total_usdt"] == round(3000 * 3 + 600 + 0.5 + 20 * 5, 2)


def test_one_chain_down_keeps_others_and_is_not_cached():
    r = _run(_transport(fail_chain="bsc"))
    assert r["errors"] == ["BNB Chain"]
    bsc = next(c for c in r["chains"] if c["chain"] == "bsc")
    assert bsc["assets"] == [] and bsc["error"]
    assert r["total_usdt"] == round(3000 * 3 + 0.5 + 20 * 4, 2)
    assert ADDR.lower() not in wb._cache


def test_missing_price_gives_no_total():
    r = _run(_transport(prices={"ETHUSDT": "3000", "BNBUSDT": "600"}))  # нет POL
    pol = next(a for c in r["chains"] if c["chain"] == "polygon" for a in c["assets"] if a["native"])
    assert pol["usdt"] is None
    assert r["total_usdt"] is None  # не показываем заниженную сумму
