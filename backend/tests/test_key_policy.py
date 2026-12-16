"""Ключи бирж: без права вывода; торговый — только с привязкой к IP (domain/terminal/key_policy.py)."""
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

import app.adapters.bybit_executor as bybit_executor
from app.application import key_check
from app.domain.terminal import key_policy as kp


def bybit(read_only=0, ips=("5.253.63.201",), wallet=("AccountTransfer",)):
    return {"readOnly": read_only, "ips": list(ips),
            "permissions": {"ContractTrade": ["Order", "Position"], "Wallet": list(wallet)}}


# ---------- Bybit ----------

def test_bybit_trade_key_bound_to_ip_without_withdraw_passes():
    assert kp.bybit_problems(bybit()) == []


def test_bybit_withdraw_is_refused():
    problems = kp.bybit_problems(bybit(wallet=("AccountTransfer", "Withdraw")))
    assert problems == [kp.withdraw_problem()]


@pytest.mark.parametrize("ips", [(), ("*",), ("",), ("1.2.3.4", "*")])
def test_bybit_trade_key_without_ip_is_refused(ips):
    assert kp.bybit_problems(bybit(ips=ips)) == [kp.ip_problem()]


def test_bybit_unbound_ips_none_is_refused():
    info = bybit()
    info["ips"] = None
    assert kp.bybit_problems(info) == [kp.ip_problem()]


def test_bybit_read_only_key_needs_no_ip():
    assert kp.bybit_problems(bybit(read_only=1, ips=())) == []


def test_bybit_read_only_key_with_withdraw_is_still_refused():
    assert kp.bybit_problems(bybit(read_only=1, ips=(), wallet=("Withdraw",))) == [kp.withdraw_problem()]


def test_ip_problem_names_server_ip():
    assert "5.253.63.201" in kp.bybit_problems(bybit(ips=()), "5.253.63.201")[0]


# ---------- Bitget ----------

def test_bitget_classic_trade_key_with_ip_passes():
    assert kp.bitget_problems({"authorities": ["coow", "cpow"], "ips": "5.253.63.201"}) == []


def test_bitget_classic_withdraw_and_no_ip_are_both_reported():
    problems = kp.bitget_problems({"authorities": ["coow", "wwow"], "ips": ""})
    assert problems == [kp.withdraw_problem(), kp.ip_problem()]


def test_bitget_classic_read_only_needs_no_ip():
    assert kp.bitget_problems({"authorities": ["coor", "cpor"], "ips": ""}) == []


def test_bitget_uta_comma_separated_ips_and_withdraw():
    assert kp.bitget_problems({"permType": "read-and-write", "permissions": ["uta_trade"],
                               "ips": "1.1.1.1,5.253.63.201"}) == []
    assert kp.bitget_problems({"permType": "read-and-write", "permissions": ["uta_trade", "withdraw"],
                               "ips": "5.253.63.201"}) == [kp.withdraw_problem()]
    assert kp.bitget_problems({"permType": "read-only", "permissions": ["uta_mgt"], "ips": ""}) == []


# ---------- проверка у биржи ----------

def fake_bybit(monkeypatch, result):
    class Fake:
        def __init__(self, **kw):
            pass
        api_key_info = AsyncMock(return_value=result)
    monkeypatch.setattr(bybit_executor, "BybitExecutorAdapter", Fake)


@pytest.mark.asyncio
async def test_bybit_refusal_for_withdraw_key(monkeypatch):
    fake_bybit(monkeypatch, {"ok": True, "info": bybit(wallet=("Withdraw",))})
    assert "вывода" in await key_check.bybit_key_refusal("k", "s")


@pytest.mark.asyncio
async def test_bybit_good_key_is_accepted(monkeypatch):
    fake_bybit(monkeypatch, {"ok": True, "info": bybit()})
    assert await key_check.bybit_key_refusal("k", "s") is None


@pytest.mark.asyncio
async def test_bybit_unreachable_is_refused_not_accepted(monkeypatch):
    fake_bybit(monkeypatch, {"ok": False, "error": "API key is invalid."})
    refusal = await key_check.bybit_key_refusal("k", "s")
    assert refusal and "API key is invalid." in refusal


@pytest.mark.asyncio
async def test_bybit_testnet_is_not_checked(monkeypatch):
    fake_bybit(monkeypatch, {"ok": False, "error": "should not be called"})
    assert await key_check.bybit_key_refusal("k", "s", testnet=True) is None


@pytest.mark.asyncio
async def test_bitget_refusal_uses_adapter_key_info():
    adapter = AsyncMock()
    adapter.key_info = AsyncMock(return_value={"ok": True, "info": {"authorities": ["coow"], "ips": ""}})
    assert "IP" in await key_check.bitget_key_refusal(adapter)


def test_refuse_raises_400_only_with_text():
    key_check.refuse(None)
    with pytest.raises(HTTPException) as e:
        key_check.refuse("нет")
    assert e.value.status_code == 400
