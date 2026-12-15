"""Проверка прав ключа биржи при добавлении (правила — domain/terminal/key_policy.py).

Не смогли спросить биржу — ключ не принимаем: «не знаем, есть ли вывод» хуже отказа.
Testnet не проверяем: денег там нет.
"""
import asyncio
from typing import Optional

from fastapi import HTTPException

from app.core.config import settings
from app.domain.terminal import key_policy

CHECK_TIMEOUT_SEC = 30


async def bybit_key_refusal(api_key: str, api_secret: str, testnet: bool = False) -> Optional[str]:
    """Текст отказа или None, если ключ Bybit подходит."""
    if testnet:
        return None
    from app.adapters.bybit_executor import BybitExecutorAdapter
    ex = BybitExecutorAdapter(api_key=api_key, api_secret=api_secret)
    try:
        res = await asyncio.wait_for(ex.api_key_info(), CHECK_TIMEOUT_SEC)
    except asyncio.TimeoutError:
        res = {"ok": False, "error": "Bybit не ответил"}
    if not res["ok"]:
        return key_policy.summary([], res.get("error"))
    return key_policy.summary(key_policy.bybit_problems(res["info"], settings.SERVER_IP))


async def bitget_key_refusal(adapter) -> Optional[str]:
    """adapter — BitgetTerminalAdapter с проверяемым ключом."""
    try:
        res = await asyncio.wait_for(adapter.key_info(), CHECK_TIMEOUT_SEC)
    except asyncio.TimeoutError:
        res = {"ok": False, "error": "Bitget не ответил"}
    if not res["ok"]:
        return key_policy.summary([], res.get("error"))
    return key_policy.summary(key_policy.bitget_problems(res["info"], settings.SERVER_IP))


def refuse(refusal: Optional[str]) -> None:
    if refusal:
        raise HTTPException(status_code=400, detail=refusal)
