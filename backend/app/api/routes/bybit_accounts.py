from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from pydantic import BaseModel
from typing import Optional, List

from app.core.database import get_db
from app.api.deps import get_current_user
from app.models import User
from app.models.bybit_account import BybitAccount
from app.application.key_check import refuse
from app.gateway.client import call as gateway_call

router = APIRouter()


class BybitAccountCreate(BaseModel):
    name: str
    api_key: str
    api_secret: str
    testnet: bool = False


class BybitAccountUpdate(BaseModel):
    name: Optional[str] = None
    api_key: Optional[str] = None
    api_secret: Optional[str] = None
    testnet: Optional[bool] = None


class BybitAccountResponse(BaseModel):
    id: int
    name: str
    api_key_hint: str
    testnet: bool

    class Config:
        from_attributes = True


def _hint(tail: str) -> str:
    """tail — последние символы ключа (их отдаёт шлюз бирж: у api ключа шифрования нет)."""
    return "..." + tail[-6:] if len(tail) > 6 else "..."


async def _tails(user_id: int, accounts) -> list:
    if not accounts:
        return []
    return await gateway_call("keys.tails", user_id=user_id, items=[
        {"exchange": "bybit", "account_id": a.id, "field": "api_key"} for a in accounts])


@router.get("/", response_model=List[BybitAccountResponse])
async def get_bybit_accounts(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(BybitAccount).where(BybitAccount.user_id == current_user.id)
    )
    accounts = result.scalars().all()
    tails = await _tails(current_user.id, accounts)
    return [
        BybitAccountResponse(
            id=a.id,
            name=a.name,
            api_key_hint=_hint(tail),
            testnet=a.testnet,
        )
        for a, tail in zip(accounts, tails)
    ]


@router.post("/", response_model=BybitAccountResponse)
async def create_bybit_account(
    data: BybitAccountCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Ключ проверяется у биржи: без права вывода, торговый — с привязкой к IP (testnet — без проверки)."""
    prepared = await gateway_call("keys.prepare", timeout=40, exchange="bybit", user_id=current_user.id,
                                  values={"api_key": data.api_key, "api_secret": data.api_secret},
                                  testnet=data.testnet)
    refuse(prepared["refusal"])
    account = BybitAccount(
        user_id=current_user.id,
        name=data.name,
        api_key=prepared["sealed"]["api_key"],
        api_secret=prepared["sealed"]["api_secret"],
        testnet=data.testnet,
    )
    db.add(account)
    await db.commit()
    await db.refresh(account)
    return BybitAccountResponse(
        id=account.id,
        name=account.name,
        api_key_hint=_hint(prepared["tails"].get("api_key", "")),
        testnet=account.testnet,
    )


@router.put("/{account_id}", response_model=BybitAccountResponse)
async def update_bybit_account(
    account_id: int,
    data: BybitAccountUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(BybitAccount).where(
            BybitAccount.id == account_id,
            BybitAccount.user_id == current_user.id,
        )
    )
    account = result.scalar_one_or_none()
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")

    tail = None
    if data.api_key is not None or data.api_secret is not None or data.testnet is not None:
        # итоговый ключ (новый или сохранённый) проверяет и шифрует шлюз бирж
        prepared = await gateway_call("keys.prepare", timeout=40, exchange="bybit", user_id=current_user.id,
                                      account_id=account.id, testnet=data.testnet,
                                      values={"api_key": data.api_key, "api_secret": data.api_secret})
        refuse(prepared["refusal"])
        if data.api_key is not None:
            account.api_key = prepared["sealed"]["api_key"]
        if data.api_secret is not None:
            account.api_secret = prepared["sealed"]["api_secret"]
        tail = prepared["tails"].get("api_key", "")

    if data.name is not None:
        account.name = data.name
    if data.testnet is not None:
        account.testnet = data.testnet

    await db.commit()
    await db.refresh(account)
    if tail is None:
        tail = (await _tails(current_user.id, [account]))[0]
    return BybitAccountResponse(
        id=account.id,
        name=account.name,
        api_key_hint=_hint(tail),
        testnet=account.testnet,
    )


@router.delete("/{account_id}")
async def delete_bybit_account(
    account_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(BybitAccount).where(
            BybitAccount.id == account_id,
            BybitAccount.user_id == current_user.id,
        )
    )
    account = result.scalar_one_or_none()
    if not account:
        raise HTTPException(status_code=404, detail="Account not found")

    await db.delete(account)
    await db.commit()
    return {"ok": True}
