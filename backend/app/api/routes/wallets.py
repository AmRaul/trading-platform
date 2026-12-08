"""Кошельки пользователя (EVM-адреса) и их балансы по сетям — только чтение, без ключей."""
import asyncio
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.database import get_db
from app.models import User
from app.models.wallet import Wallet
from app.services.wallet_balances import normalize_address, wallet_balances

router = APIRouter()


class WalletCreate(BaseModel):
    name: str
    address: str


class WalletUpdate(BaseModel):
    name: Optional[str] = None


class WalletResponse(BaseModel):
    id: int
    name: str
    address: str

    class Config:
        from_attributes = True


async def _own(db: AsyncSession, user: User, wallet_id: int) -> Wallet:
    w = (await db.execute(select(Wallet).where(Wallet.id == wallet_id, Wallet.user_id == user.id))).scalar_one_or_none()
    if not w:
        raise HTTPException(status_code=404, detail="Кошелёк не найден")
    return w


@router.get("/", response_model=List[WalletResponse])
async def list_wallets(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    rows = await db.execute(select(Wallet).where(Wallet.user_id == current_user.id).order_by(Wallet.id))
    return rows.scalars().all()


@router.post("/", response_model=WalletResponse)
async def create_wallet(data: WalletCreate, db: AsyncSession = Depends(get_db),
                        current_user: User = Depends(get_current_user)):
    try:
        address = normalize_address(data.address)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    name = data.name.strip() or address[:6] + "…" + address[-4:]
    dup = await db.execute(select(Wallet).where(Wallet.user_id == current_user.id, Wallet.address == address))
    if dup.scalar_one_or_none():
        raise HTTPException(status_code=409, detail="Этот кошелёк уже добавлен")
    w = Wallet(user_id=current_user.id, name=name, address=address)
    db.add(w)
    await db.commit()
    await db.refresh(w)
    return w


@router.put("/{wallet_id}", response_model=WalletResponse)
async def update_wallet(wallet_id: int, data: WalletUpdate, db: AsyncSession = Depends(get_db),
                        current_user: User = Depends(get_current_user)):
    w = await _own(db, current_user, wallet_id)
    if data.name is not None and data.name.strip():
        w.name = data.name.strip()
    await db.commit()
    await db.refresh(w)
    return w


@router.delete("/{wallet_id}")
async def delete_wallet(wallet_id: int, db: AsyncSession = Depends(get_db),
                        current_user: User = Depends(get_current_user)):
    w = await _own(db, current_user, wallet_id)
    await db.delete(w)
    await db.commit()
    return {"ok": True}


@router.get("/balances")
async def all_balances(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Балансы всех кошельков пользователя по сетям и общий итог в USDT."""
    rows = (await db.execute(select(Wallet).where(Wallet.user_id == current_user.id).order_by(Wallet.id))).scalars().all()
    results = await asyncio.gather(*(wallet_balances(w.address) for w in rows))
    wallets = [{"id": w.id, "name": w.name, **r} for w, r in zip(rows, results)]
    totals = [x["total_usdt"] for x in wallets]
    return {"wallets": wallets,
            "total_usdt": round(sum(totals), 2) if all(t is not None for t in totals) else None}
