"""Портфель: баланс и позиции счёта Bybit, позиции бумажных ботов по mark-цене."""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.adapters.bybit_executor import BybitExecutorAdapter
from app.api.routes.portfolio import paper_rows


def _ex(client):
    ex = BybitExecutorAdapter.__new__(BybitExecutorAdapter)
    ex._testnet, ex._hedge, ex._client = False, False, client
    return ex


POS = {"symbol": "SOLUSDT", "side": "Sell", "size": "2", "avgPrice": "150", "markPrice": "140",
       "positionValue": "280", "unrealisedPnl": "20", "leverage": "3", "liqPrice": "", "stopLoss": "160",
       "takeProfit": "0", "createdTime": "1700000000000"}


@pytest.mark.asyncio
async def test_open_positions_skips_empty_rows():
    c = MagicMock()
    c.get_positions.return_value = {"retCode": 0, "result": {"list": [POS, {**POS, "symbol": "ETHUSDT", "size": "0"}]}}
    res = await _ex(c).open_positions()
    assert res["ok"] and len(res["positions"]) == 1
    p = res["positions"][0]
    assert (p["symbol"], p["side"], p["size"], p["unrealized_pnl"], p["stop_loss"], p["take_profit"], p["liq_price"]) == \
        ("SOLUSDT", "SHORT", 2.0, 20.0, 160.0, None, None)


@pytest.mark.asyncio
async def test_open_positions_api_error():
    c = MagicMock()
    c.get_positions.return_value = {"retCode": 10003, "retMsg": "API key is invalid."}
    assert await _ex(c).open_positions() == {"ok": False, "error": "API key is invalid."}


@pytest.mark.asyncio
async def test_wallet_balance_unified():
    c = MagicMock()
    c.get_wallet_balance.return_value = {"retCode": 0, "result": {"list": [{
        "totalEquity": "1050.5", "totalWalletBalance": "1000", "totalAvailableBalance": "800",
        "totalPerpUPL": "50.5", "totalInitialMargin": "200"}]}}
    b = await _ex(c).wallet_balance()
    assert b == {"ok": True, "account_type": "UNIFIED", "equity": 1050.5, "wallet": 1000.0,
                 "available": 800.0, "unrealized_pnl": 50.5, "margin": 200.0}


@pytest.mark.asyncio
async def test_wallet_balance_falls_back_to_classic_contract():
    c = MagicMock()
    c.get_wallet_balance.side_effect = [
        {"retCode": 10001, "retMsg": "accountType only support UNIFIED"},
        {"retCode": 0, "result": {"list": [{"coin": [
            {"coin": "BTC", "equity": "1"},
            {"coin": "USDT", "equity": "510", "walletBalance": "500", "availableToWithdraw": "400",
             "unrealisedPnl": "10", "totalPositionIM": "100"}]}]}},
    ]
    b = await _ex(c).wallet_balance()
    assert b["account_type"] == "CONTRACT" and b["equity"] == 510.0 and b["available"] == 400.0
    assert c.get_wallet_balance.call_args_list[1].kwargs == {"accountType": "CONTRACT", "coin": "USDT"}


def _hit(symbol, side, size, avg, sl=None):
    pos = SimpleNamespace(total_size=size, average_price=avg, trailing_sl=None, current_sl=sl)
    return {"bot_id": 1, "name": "b", "position": pos, "bot": SimpleNamespace(forward_test="donchian/long")}


def test_paper_rows_pnl_by_mark_and_side():
    """total_size бота — объём в USDT: 200 USDT по 100 = 2 ETH; +10% цены = +20 USDT."""
    bots = {(None, "ETHUSDT", "LONG"): _hit("ETHUSDT", "LONG", 200, 100, sl=90),
            (None, "SOLUSDT", "SHORT"): _hit("SOLUSDT", "SHORT", 500, 50),
            (None, "XRPUSDT", "LONG"): _hit("XRPUSDT", "LONG", 0, 1)}  # закрытая по размеру — пропускается
    rows = paper_rows(bots, {"ETHUSDT": 110.0})
    eth, sol = rows
    assert eth["size"] == 2 and eth["value_usdt"] == 220.0
    assert eth["unrealized_pnl"] == 20.0 and eth["stop_loss"] == 90 and eth["forward_test"] == "donchian/long"
    assert sol["mark_price"] is None and sol["unrealized_pnl"] is None and sol["value_usdt"] == 500.0
    assert len(rows) == 2


# --- сборка аккаунта и итоги -----------------------------------------------------------

import asyncio  # noqa: E402

from app.api.routes import portfolio as pf  # noqa: E402

ACC = SimpleNamespace(id=7, name="Main")
BAL = {"ok": True, "account_type": "UNIFIED", "equity": 1000.0, "wallet": 990.0, "available": 700.0,
       "unrealized_pnl": 10.0, "margin": 300.0}


class _Reader:
    def __init__(self, bal=BAL, pos=None, delay=0.0):
        self.bal, self.delay = bal, delay
        self.pos = pos if pos is not None else {"ok": True, "positions": [
            {"symbol": "SOLUSDT", "side": "SHORT", "unrealized_pnl": 20.0},
            {"symbol": "ETHUSDT", "side": "LONG", "unrealized_pnl": -5.0}]}

    async def wallet_balance(self):
        await asyncio.sleep(self.delay)
        return self.bal

    async def open_positions(self):
        return self.pos


@pytest.mark.asyncio
async def test_account_positions_tagged_with_bot():
    bots = {(7, "SOLUSDT", "SHORT"): {"bot_id": 3, "name": "alt short"},
            (8, "ETHUSDT", "LONG"): {"bot_id": 4, "name": "чужой аккаунт"}}  # другой аккаунт — не наш на этом
    a = await pf._exchange_account("bybit", ACC, _Reader(), bots)
    assert a["ok"] and a["balance"] == BAL
    tags = {p["symbol"]: p["bot"] for p in a["positions"]}
    assert tags == {"SOLUSDT": {"bot_id": 3, "name": "alt short"}, "ETHUSDT": None}


@pytest.mark.asyncio
async def test_account_without_reader_and_with_api_error():
    a = await pf._exchange_account("cryptorg", ACC, None, {})
    assert not a["ok"] and "ключа" in a["error"] and a["positions"] == []
    a = await pf._exchange_account("bybit", ACC, _Reader(pos={"ok": False, "error": "API key is invalid."}), {})
    assert not a["ok"] and a["error"] == "API key is invalid."


@pytest.mark.asyncio
async def test_balance_failure_keeps_positions():
    a = await pf._exchange_account("bybit", ACC, _Reader(bal={"ok": False, "error": "timeout"}), {})
    assert a["ok"] and a["balance"] is None and a["balance_error"] == "timeout" and len(a["positions"]) == 2


@pytest.mark.asyncio
async def test_account_timeout(monkeypatch):
    monkeypatch.setattr(pf, "ACCOUNT_TIMEOUT_SEC", 0.01)
    a = await pf._exchange_account("bybit", ACC, _Reader(delay=1), {})
    assert not a["ok"] and a["error"] == "биржа не ответила"


def test_summary_counts_only_reachable_accounts_and_skips_paper_in_equity():
    ok = {"name": "Main", "ok": True, "balance": BAL,
          "positions": [{"unrealized_pnl": 20.0}, {"unrealized_pnl": -5.0}]}
    no_bal = {"name": "Second", "ok": True, "balance": None, "positions": [{"unrealized_pnl": 1.0}]}
    down = {"name": "Cryptorg", "ok": False, "balance": None, "positions": []}
    paper = [{"unrealized_pnl": 7.0, "value_usdt": 100.0}, {"unrealized_pnl": None, "value_usdt": 50.0}]
    s = pf.summarize([ok, no_bal, down], paper)
    assert s["summary"] == {"equity_usdt": 1000.0, "other_usdt": 0, "total_usdt": 1000.0,
                            "accounts_without_balance": ["Second", "Cryptorg"],
                            "open_positions": 3, "unrealized_pnl": 16.0}
    assert s["paper"]["unrealized_pnl"] == 7.0 and s["paper"]["value_usdt"] == 150.0


# ---------- финансирование и Earn Bybit ----------

@pytest.mark.asyncio
async def test_other_wallets_funding_and_earn():
    c = MagicMock()
    c.endpoint = "https://api.bybit.com"
    c.get_coins_balance.return_value = {"retCode": 0, "result": {"balance": [
        {"coin": "USDT", "walletBalance": "120.5"}, {"coin": "BTC", "walletBalance": "0"}]}}

    def earn(method, path, query, auth):
        if query["category"] == "FlexibleSaving":
            return {"retCode": 0, "result": {"list": [{"coin": "USDT", "amount": "1000", "claimableYield": "1.5"},
                                                      {"coin": "ETH", "amount": "0.5", "claimableYield": "0"}]}}
        raise Exception("Permission denied (ErrCode: 10005)")
    c._submit_request.side_effect = earn
    w = await _ex(c).other_wallets()
    assert w["funding"] == {"ok": True, "coins": [{"coin": "USDT", "amount": 120.5}]}   # нули не показываем
    assert w["earn"]["ok"] and {x["coin"]: x["amount"] for x in w["earn"]["coins"]} == {"USDT": 1001.5, "ETH": 0.5}


@pytest.mark.asyncio
async def test_other_wallets_without_permissions():
    c = MagicMock()
    c.endpoint = "https://api.bybit.com"
    c.get_coins_balance.side_effect = Exception("Permission denied (ErrCode: 10005)")
    c._submit_request.side_effect = Exception("Permission denied (ErrCode: 10005)")
    w = await _ex(c).other_wallets()
    assert not w["funding"]["ok"] and "права" in w["funding"]["error"]
    assert not w["earn"]["ok"] and "права" in w["earn"]["error"]


def test_value_wallets_and_total():
    from app.api.routes import portfolio as pf
    prices = {"ETHUSDT": 2000.0}
    v = pf.value_wallets({"funding": {"ok": True, "coins": [{"coin": "USDT", "amount": 100.0}, {"coin": "XYZ", "amount": 5.0}]},
                          "earn": {"ok": True, "coins": [{"coin": "ETH", "amount": 0.5}]}}, prices)
    assert v["funding"]["usd_total"] == 100.0 and v["funding"]["coins"][1]["usd"] is None   # без цены — не в сумме
    assert v["earn"]["usd_total"] == 1000.0 and v["earn"]["title"] == "Earn"
    acc = {"kind": "bybit", "id": 1, "name": "Main", "ok": True, "balance": {"equity": 500.0}, "positions": [],
           "other_wallets": v}
    s = pf.summarize([acc], [])["summary"]
    assert (s["equity_usdt"], s["other_usdt"], s["total_usdt"]) == (500.0, 1100.0, 1600.0)


@pytest.mark.asyncio
async def test_cryptorg_account_has_no_funding_or_earn():
    """Cryptorg читается адаптером Bybit, но финансирования и Earn у него нет — не запрашиваем и не показываем."""
    from app.api.routes import portfolio as pf
    c = MagicMock()
    c.get_wallet_balance.return_value = {"retCode": 0, "result": {"list": [{"totalEquity": "100"}]}}
    c.get_positions.return_value = {"retCode": 0, "result": {"list": []}}
    reader = _ex(c)
    acc = SimpleNamespace(id=5, name="Cryptorg")
    r = await pf._exchange_account("cryptorg", acc, reader, {})
    assert r["ok"] and "other_wallets" not in r
    c.get_coins_balance.assert_not_called()
    r = await pf._exchange_account("bybit", acc, reader, {})
    assert "other_wallets" in r
