"""
Терминал: ручная торговля без бота на счетах пользователя (Bybit по API-ключу, Cryptorg вебхуком)
+ свечи с индикаторами для графика. Адрес счёта — /{exchange}/{account_id}: у Bybit и Cryptorg
свои таблицы аккаунтов. Что умеет площадка (лимиты, отмена, перенос, частичное закрытие) —
capabilities в /accounts.

Безопасность:
- аккаунт — только свой (user_id);
- позицию по монете и стороне, которую ведёт наш бот на этом аккаунте (активен или есть открытая
  позиция), терминал не трогает: на бирже это одна позиция, ручной ордер сломал бы учёт бота;
- проверки ордера (размер, плечо, SL/TP по нужную сторону цены) — app/domain/terminal/orders.py;
- каждый ордер, отмена, перенос, SL/TP и закрытие пишутся в лог: кто, что, ответ биржи.
"""
import asyncio
import logging
import time
from typing import List, Optional

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.bybit_market_data import BybitMarketDataAdapter
from app.adapters.bybit_terminal import BybitTerminalAdapter
from app.adapters.cryptorg_executor import CryptorgExecutorAdapter
from app.adapters.cryptorg_terminal import CAPABILITIES as CRYPTORG_CAPS, CryptorgTerminalAdapter
from app.adapters.executor_factory import cryptorg_reader
from app.api.deps import get_current_user
from app.core.database import get_db
from app.core.encryption import decrypt
from app.domain.indicators.standard import INDICATORS, compute
from app.domain.signals.chart_series import INTERVAL_MS
from app.domain.terminal.orders import OrderRequest, validate_stops
from app.models import Bot, Position, User
from app.models.bybit_account import BybitAccount
from app.models.cryptorg_account import CryptorgAccount
from app.services.cryptorg import get_cryptorg_client

logger = logging.getLogger(__name__)
router = APIRouter()

TIMEFRAMES = set(INTERVAL_MS)
MAX_BARS = 3000
WARMUP_BARS = 1000
STATE_TIMEOUT_SEC = 20


EXCHANGES = {"bybit": BybitAccount, "cryptorg": CryptorgAccount}
BYBIT_CAPS = {"limit": True, "cancel": True, "amend": True, "partial_close": True}


def terminal_for(exchange: str, account):
    """Отдельная функция — подменяется в тестах."""
    if exchange == "bybit":
        return BybitTerminalAdapter(api_key=decrypt(account.api_key), api_secret=decrypt(account.api_secret),
                                    testnet=account.testnet)
    reader = None
    if account.api_key and account.api_secret:
        reader = BybitTerminalAdapter(api_key=decrypt(account.api_key), api_secret=decrypt(account.api_secret))
    return CryptorgTerminalAdapter(CryptorgExecutorAdapter(get_cryptorg_client(account),
                                                           reader=cryptorg_reader(account)), reader)


async def _account(db: AsyncSession, user: User, exchange: str, account_id: int):
    model = EXCHANGES.get(exchange)
    if model is None:
        raise HTTPException(status_code=404, detail="Биржа: bybit или cryptorg")
    acc = (await db.execute(select(model).where(model.id == account_id,
                                                model.user_id == user.id))).scalar_one_or_none()
    if not acc:
        raise HTTPException(status_code=404, detail="Аккаунт не найден")
    return acc


def _account_col(exchange: str):
    return Bot.bybit_account_id if exchange == "bybit" else Bot.account_id


async def bot_guard(db: AsyncSession, user: User, exchange: str, account_id: int, symbol: str,
                    side: str) -> Optional[Bot]:
    """Бот, который ведёт эту монету и сторону на этом аккаунте: активен или держит открытую позицию."""
    sides = [side, "NEUTRAL"]  # straddle держит обе стороны
    bots = (await db.execute(select(Bot).where(
        Bot.user_id == user.id, Bot.exchange == exchange, _account_col(exchange) == account_id,
        Bot.symbol == symbol, Bot.side.in_(sides)))).scalars().all()
    if not bots:
        return None
    for b in bots:
        if b.is_active:
            return b
    open_pos = (await db.execute(select(Position.bot_id).where(
        Position.bot_id.in_([b.id for b in bots]), Position.is_open == True))).scalars().first()  # noqa: E712
    return next((b for b in bots if b.id == open_pos), None) if open_pos else None


async def _guard_or_409(db, user, exchange, account_id, symbol, side):
    bot = await bot_guard(db, user, exchange, account_id, symbol, side)
    if bot:
        raise HTTPException(status_code=409, detail=(
            f"{symbol} {side} на этом аккаунте ведёт бот #{bot.id} «{bot.name}» — на бирже это одна позиция. "
            f"Управляйте через бота или остановите его."))


def _audit(user: User, exchange: str, account_id: int, action: str, payload, result) -> None:
    logger.info("terminal user=%s account=%s:%s action=%s payload=%s result=%s",
                user.id, exchange, account_id, action, payload, result)


def _fail(result: dict):
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error") or "биржа отклонила запрос")
    return result


def _symbol(s: str) -> str:
    return s.strip().upper()


# ---------- счёт ----------

@router.get("/accounts")
async def accounts(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    bybit = (await db.execute(select(BybitAccount).where(BybitAccount.user_id == current_user.id)
                              .order_by(BybitAccount.id))).scalars().all()
    cryptorg = (await db.execute(select(CryptorgAccount).where(CryptorgAccount.user_id == current_user.id)
                                 .order_by(CryptorgAccount.id))).scalars().all()
    out = [{"id": a.id, "name": a.name, "exchange": "bybit", "testnet": a.testnet, "capabilities": BYBIT_CAPS,
            "warning": None} for a in bybit]
    out += [{"id": a.id, "name": a.name, "exchange": "cryptorg", "testnet": False, "capabilities": CRYPTORG_CAPS,
             "warning": None if a.api_key else "нет ключа Bybit «только чтение» — счёт не виден"} for a in cryptorg]
    return out


@router.get("/{exchange}/{account_id}/state")
async def state(exchange: str, account_id: int, db: AsyncSession = Depends(get_db),
                current_user: User = Depends(get_current_user)):
    """Баланс, открытые позиции и активные ордера счёта. Позиции ботов помечены — их терминал не трогает."""
    acc = await _account(db, current_user, exchange, account_id)
    ex = terminal_for(exchange, acc)
    try:
        bal, pos, orders = await asyncio.wait_for(
            asyncio.gather(ex.wallet_balance(), ex.open_positions(), ex.open_orders()), STATE_TIMEOUT_SEC)
    except asyncio.TimeoutError:
        raise HTTPException(status_code=504, detail="Bybit не ответил")
    if not pos.get("ok"):
        raise HTTPException(status_code=502, detail=pos.get("error") or "биржа не отдала позиции")
    bots = (await db.execute(select(Bot).where(
        Bot.user_id == current_user.id, Bot.exchange == exchange, _account_col(exchange) == account_id,
        or_(Bot.is_active == True, Bot.id.in_(select(Position.bot_id).where(Position.is_open == True))),  # noqa: E712
    ))).scalars().all()
    managed = {}
    for b in bots:
        for s in (("LONG", "SHORT") if b.side == "NEUTRAL" else (b.side,)):
            managed[(b.symbol, s)] = {"bot_id": b.id, "name": b.name}
    for p in pos["positions"]:
        p["bot"] = managed.get((p["symbol"], p["side"]))
    return {
        "account": {"id": acc.id, "name": acc.name, "exchange": exchange,
                    "testnet": bool(getattr(acc, "testnet", False))},
        "balance": bal if bal.get("ok") else None,
        "balance_error": None if bal.get("ok") else bal.get("error"),
        "positions": pos["positions"],
        "orders": orders.get("orders", []) if orders.get("ok") else [],
        "orders_error": None if orders.get("ok") else orders.get("error"),
        "bot_managed": [{"symbol": k[0], "side": k[1], **v} for k, v in managed.items()],
    }


# ---------- ордера ----------

class OrderIn(BaseModel):
    symbol: str = Field(..., min_length=5, max_length=30)
    side: str
    order_type: str = "market"
    amount_usdt: float = Field(..., gt=0)
    leverage: int = Field(3, ge=1, le=125)
    price: Optional[float] = None
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None
    client_id: Optional[str] = Field(None, max_length=36)


@router.post("/{exchange}/{account_id}/orders")
async def place_order(exchange: str, account_id: int, body: OrderIn, db: AsyncSession = Depends(get_db),
                      current_user: User = Depends(get_current_user)):
    acc = await _account(db, current_user, exchange, account_id)
    req = OrderRequest(symbol=_symbol(body.symbol), side=body.side.upper(), order_type=body.order_type.lower(),
                       amount_usdt=body.amount_usdt, leverage=body.leverage, price=body.price,
                       stop_loss=body.stop_loss, take_profit=body.take_profit, client_id=body.client_id)
    await _guard_or_409(db, current_user, exchange, account_id, req.symbol, req.side)
    result = await terminal_for(exchange, acc).place(req)
    _audit(current_user, exchange, account_id, "place", body.model_dump(), result)
    return _fail(result)


class CancelIn(BaseModel):
    symbol: str


@router.post("/{exchange}/{account_id}/orders/{order_id}/cancel")
async def cancel_order(exchange: str, account_id: int, order_id: str, body: CancelIn, db: AsyncSession = Depends(get_db),
                       current_user: User = Depends(get_current_user)):
    acc = await _account(db, current_user, exchange, account_id)
    result = await terminal_for(exchange, acc).cancel(_symbol(body.symbol), order_id)
    _audit(current_user, exchange, account_id, "cancel", {"order_id": order_id, **body.model_dump()}, result)
    return _fail(result)


class AmendIn(BaseModel):
    symbol: str
    price: float = Field(..., gt=0)


@router.post("/{exchange}/{account_id}/orders/{order_id}/amend")
async def amend_order(exchange: str, account_id: int, order_id: str, body: AmendIn, db: AsyncSession = Depends(get_db),
                      current_user: User = Depends(get_current_user)):
    acc = await _account(db, current_user, exchange, account_id)
    result = await terminal_for(exchange, acc).amend_price(_symbol(body.symbol), order_id, body.price)
    _audit(current_user, exchange, account_id, "amend", {"order_id": order_id, **body.model_dump()}, result)
    return _fail(result)


# ---------- позиции ----------

class StopsIn(BaseModel):
    symbol: str
    side: str
    stop_loss: Optional[float] = Field(None, ge=0, description="None — не менять, 0 — снять")
    take_profit: Optional[float] = Field(None, ge=0, description="None — не менять, 0 — снять")


@router.post("/{exchange}/{account_id}/positions/stops")
async def set_stops(exchange: str, account_id: int, body: StopsIn, db: AsyncSession = Depends(get_db),
                    current_user: User = Depends(get_current_user)):
    acc = await _account(db, current_user, exchange, account_id)
    symbol, side = _symbol(body.symbol), body.side.upper()
    await _guard_or_409(db, current_user, exchange, account_id, symbol, side)
    ex = terminal_for(exchange, acc)
    mark = await ex.mark_price(symbol)
    if not mark:
        raise HTTPException(status_code=502, detail=f"нет цены {symbol} — у аккаунта нет доступа к счёту?")
    errors = validate_stops(side, mark, body.stop_loss, body.take_profit)
    if errors:
        raise HTTPException(status_code=400, detail="; ".join(errors))
    result = await ex.set_stops(symbol, side, body.stop_loss, body.take_profit)
    _audit(current_user, exchange, account_id, "stops", body.model_dump(), result)
    return _fail(result)


class CloseIn(BaseModel):
    symbol: str
    side: str
    fraction: float = Field(1.0, gt=0, le=1)
    price: Optional[float] = Field(None, gt=0, description="None — по рынку, цена — лимитом (reduce-only)")


@router.post("/{exchange}/{account_id}/positions/close")
async def close_position(exchange: str, account_id: int, body: CloseIn, db: AsyncSession = Depends(get_db),
                         current_user: User = Depends(get_current_user)):
    acc = await _account(db, current_user, exchange, account_id)
    symbol, side = _symbol(body.symbol), body.side.upper()
    await _guard_or_409(db, current_user, exchange, account_id, symbol, side)
    result = await terminal_for(exchange, acc).close(symbol, side, body.fraction, body.price)
    _audit(current_user, exchange, account_id, "close", body.model_dump(), result)
    return _fail(result)


# ---------- свечи и индикаторы ----------

@router.get("/indicators")
async def indicators_list(current_user: User = Depends(get_current_user)):
    return INDICATORS


@router.get("/candles")
async def candles(symbol: str = Query(..., min_length=5, max_length=30), timeframe: str = Query("15"),
                  bars: int = Query(1000, ge=50, le=MAX_BARS), indicators: str = Query(""),
                  current_user: User = Depends(get_current_user)):
    """Свечи Bybit (USDT-перп) + индикаторы по формулам TradingView. Индикаторы считаются с прогревом
    WARMUP_BARS свечей до первой показанной — рекурсивные средние успевают сойтись."""
    sym = _symbol(symbol)
    if timeframe not in TIMEFRAMES:
        raise HTTPException(status_code=400, detail=f"timeframe: один из {sorted(TIMEFRAMES)}")
    iv = INTERVAL_MS[timeframe]
    to_ms = int(time.time() * 1000)
    shown_from = to_ms - bars * iv
    start = shown_from - (WARMUP_BARS * iv if indicators.strip() else 0)
    rows = await BybitMarketDataAdapter().get_klines_range(sym, timeframe, start, to_ms)
    if not rows:
        raise HTTPException(status_code=404, detail=f"Нет свечей Bybit для {sym}")
    lines: List[dict] = []
    if indicators.strip():
        df = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])
        try:
            lines = await asyncio.to_thread(compute, df, indicators)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
    sec = lambda ms: ms // 1000  # noqa: E731
    return {
        "symbol": sym, "timeframe": timeframe,
        "candles": [{"time": sec(c["timestamp"]), "open": c["open"], "high": c["high"], "low": c["low"],
                     "close": c["close"], "volume": c["volume"]} for c in rows if c["timestamp"] >= shown_from],
        "indicators": [dict(l, points=[{"time": sec(p["time"]), "value": p["value"]}
                                       for p in l["points"] if p["time"] >= shown_from]) for l in lines],
    }
