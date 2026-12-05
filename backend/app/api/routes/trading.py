from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel
from app.core.database import get_db
from sqlalchemy import select
from app.models import User, Bot
from app.services import trader_commands
from app.api.deps import get_current_user

router = APIRouter()


async def _run(bot_id: int, db: AsyncSession, user: User, cmd: str, args: dict = None) -> dict:
    """Команда боту текущего пользователя — через trader (services/trader_commands).
    Чужой бот выглядит как несуществующий (404), чтобы не раскрывать, какие id заняты."""
    result = await db.execute(select(Bot.id).where(Bot.id == bot_id, Bot.user_id == user.id))
    if result.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="Bot not found")
    res = await trader_commands.send(cmd, bot_id, args or {})
    if not res.get("success"):
        raise HTTPException(status_code=504 if res.get("timeout") else 400, detail=res.get("error"))
    return res


class ManualEntryRequest(BaseModel):
    bot_id: int
    account_balance: float


class ManualCloseRequest(BaseModel):
    bot_id: int


class LimitEntryRequest(BaseModel):
    bot_id: int
    limit_price: float


class CancelLimitRequest(BaseModel):
    bot_id: int


class SignalEntryRequest(BaseModel):
    bot_id: int


@router.post("/entry")
async def manual_entry(
    request: ManualEntryRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    return await _run(request.bot_id, db, current_user, "entry", {"account_balance": request.account_balance})


@router.post("/entry/limit")
async def limit_entry(
    request: LimitEntryRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    return await _run(request.bot_id, db, current_user, "limit_entry", {"limit_price": request.limit_price})


@router.post("/entry/signal")
async def signal_entry(
    request: SignalEntryRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """Переводит бота в ожидание сигнала входа (config.entry_signal)."""
    return await _run(request.bot_id, db, current_user, "signal_entry")


@router.post("/entry/cancel")
async def cancel_limit_entry(
    request: CancelLimitRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    return await _run(request.bot_id, db, current_user, "cancel_entry")


@router.post("/close")
async def manual_close(
    request: ManualCloseRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    return await _run(request.bot_id, db, current_user, "close")
