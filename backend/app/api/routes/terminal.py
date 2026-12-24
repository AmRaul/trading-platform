"""
Терминал: ручная торговля без бота на счетах пользователя (Bybit по API-ключу, Cryptorg вебхуком,
Bitget через ccxt — таблица exchange_accounts)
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
import json
import logging
import time
from typing import List, Optional

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.bybit_market_data import BybitMarketDataAdapter
from app.adapters.bitget_terminal import BitgetTerminalAdapter, bitget_klines
from app.adapters.cryptorg_terminal import CAPABILITIES as CRYPTORG_CAPS
from app.api.deps import get_current_user
from app.application import candle_cache
from app.core.database import get_db, release
from app.domain.indicators.standard import INDICATORS, compute
from app.adapters import binance_flow
from app.application.big_trades import big_trades, top_per_bar
from app.domain.signals.chart_series import INTERVAL_MS
from app.domain.terminal.orders import OrderRequest, validate_stops
from app.models import Bot, Position, TerminalAction, User
from app.models.bybit_account import BybitAccount
from app.models.cryptorg_account import CryptorgAccount
from app.models.exchange_account import ExchangeAccount
from app.application.key_check import refuse
from app.gateway.client import RemoteAdapter, call as gateway_call
from app.application import terminal_state_cache

logger = logging.getLogger(__name__)
router = APIRouter()

TIMEFRAMES = set(INTERVAL_MS)
MAX_BARS = 3000
WARMUP_BARS = 1000
STATE_TIMEOUT_SEC = 20


EXCHANGES = {"bybit": BybitAccount, "cryptorg": CryptorgAccount, "bitget": ExchangeAccount}
CCXT_EXCHANGES = {"bitget"}  # счета в exchange_accounts
BYBIT_CAPS = {"limit": True, "cancel": True, "amend": True, "partial_close": True}


def terminal_for(exchange: str, account):
    """Адаптер терминала счёта. Методы выполняет шлюз бирж (ключи — только там, gateway/ops.build_terminal).
    Отдельная функция — подменяется в тестах."""
    return RemoteAdapter("terminal", exchange, account.id, account.user_id)


def reader_for(exchange: str, account, timeout: float = 30):
    """Чтение счёта (история, баланс) через шлюз; None — у счёта Cryptorg нет ключа Bybit «только чтение»."""
    if exchange == "cryptorg" and not (account.api_key and account.api_secret):
        return None
    return RemoteAdapter("reader", exchange, account.id, account.user_id, timeout=timeout)


async def _account(db: AsyncSession, user: User, exchange: str, account_id: int):
    model = EXCHANGES.get(exchange)
    if model is None:
        raise HTTPException(status_code=404, detail="Биржа: bybit, cryptorg или bitget")
    q = select(model).where(model.id == account_id, model.user_id == user.id)
    if exchange in CCXT_EXCHANGES:
        q = q.where(ExchangeAccount.exchange == exchange)
    acc = (await db.execute(q)).scalar_one_or_none()
    if not acc:
        raise HTTPException(status_code=404, detail="Аккаунт не найден")
    await release(db)   # дальше роут ждёт биржу — соединение базы ему на это время не нужно
    return acc


def _account_col(exchange: str):
    return {"bybit": Bot.bybit_account_id, "bitget": Bot.exchange_account_id}.get(exchange, Bot.account_id)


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


JOURNAL_FIELDS = ("symbol", "side", "order_type", "amount_usdt", "price", "leverage", "stop_loss", "take_profit",
                  "fraction", "client_id")


def _jsonable(v):
    return json.loads(json.dumps(v, default=str)) if v is not None else None


class journal:
    """Каждое действие терминала — строка в terminal_actions (и в лог), включая отказы:
    проверка, позиция бота (409), ошибка биржи. Ошибка записи журнала действие не ломает.

        async with journal(db, user, exchange, acc, "place", payload) as j:
            j.result = await ex.place(...)
    """

    def __init__(self, db: AsyncSession, user: User, exchange: str, account, action: str, payload: dict):
        self.db, self.user, self.exchange, self.account = db, user, exchange, account
        self.action, self.payload, self.result = action, payload, None

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        # счёт мог измениться (даже при ошибке биржи) — следующий /state без кэша
        terminal_state_cache.drop((self.exchange, self.account.id))
        res = self.result or {}
        if self.result is not None:
            ok, err = bool(res.get("success")), res.get("error")
        elif isinstance(exc, HTTPException):
            ok, err = False, str(exc.detail)
        elif exc is not None:
            ok, err = False, f"{type(exc).__name__}: {exc}"[:300]
        else:
            ok, err = True, None
        p = self.payload
        logger.info("terminal user=%s account=%s:%s action=%s payload=%s ok=%s result=%s",
                    self.user.id, self.exchange, self.account.id, self.action, p, ok, self.result or err)
        try:
            self.db.add(TerminalAction(
                user_id=self.user.id, exchange=self.exchange, account_id=self.account.id,
                account_name=getattr(self.account, "name", None), action=self.action,
                **{k: p.get(k) for k in JOURNAL_FIELDS},
                order_id=res.get("order_id") or p.get("order_id"),
                success=ok, error=(str(err)[:500] if err else None),
                request=_jsonable(p), response=_jsonable(self.result)))
            await self.db.commit()
        except Exception as e:  # журнал не должен ломать торговлю
            logger.error("terminal journal write failed: %s", e)
            try:
                await self.db.rollback()
            except Exception:
                pass
        return False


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
    ccxt_accs = (await db.execute(select(ExchangeAccount).where(ExchangeAccount.user_id == current_user.id)
                                  .order_by(ExchangeAccount.id))).scalars().all()
    out += [{"id": a.id, "name": a.name, "exchange": a.exchange, "testnet": False,
             "capabilities": BitgetTerminalAdapter.capabilities, "warning": None} for a in ccxt_accs]
    return out


class ExchangeAccountIn(BaseModel):
    exchange: str = "bitget"
    name: str = Field(..., min_length=1, max_length=60)
    api_key: str = Field(..., min_length=4)
    api_secret: str = Field(..., min_length=4)
    passphrase: str = Field(..., min_length=1)


@router.post("/accounts")
async def add_account(body: ExchangeAccountIn, db: AsyncSession = Depends(get_db),
                      current_user: User = Depends(get_current_user)):
    """Подключить счёт Bitget: ключ проверяется запросом баланса и правами (без вывода, с IP), хранится зашифрованным."""
    if body.exchange not in CCXT_EXCHANGES:
        raise HTTPException(status_code=400, detail="через эту форму подключается только Bitget")
    # проверка ключа (работает ли, права) и шифрование — в шлюзе бирж: у api ключа шифрования нет
    prepared = await gateway_call("keys.prepare", timeout=70, exchange="bitget", user_id=current_user.id,
                                  values={"api_key": body.api_key, "api_secret": body.api_secret,
                                          "passphrase": body.passphrase})
    refuse(prepared["refusal"])
    sealed = prepared["sealed"]
    acc = ExchangeAccount(user_id=current_user.id, exchange=body.exchange, name=body.name.strip(),
                          api_key=sealed["api_key"], api_secret=sealed["api_secret"], passphrase=sealed["passphrase"])
    db.add(acc)
    await db.commit()
    await db.refresh(acc)
    logger.info("terminal user=%s added %s account %s", current_user.id, acc.exchange, acc.id)
    return {"id": acc.id, "name": acc.name, "exchange": acc.exchange, "equity": prepared.get("equity")}


@router.delete("/accounts/{exchange}/{account_id}")
async def delete_account(exchange: str, account_id: int, db: AsyncSession = Depends(get_db),
                         current_user: User = Depends(get_current_user)):
    """Удалить счёт Bitget из kandle (ключ на бирже — удалить там же)."""
    if exchange not in CCXT_EXCHANGES:
        raise HTTPException(status_code=400, detail="Bybit и Cryptorg удаляются в своих разделах")
    acc = await _account(db, current_user, exchange, account_id)
    bots = (await db.execute(select(Bot.id).where(Bot.exchange_account_id == acc.id))).scalars().all()
    if bots:
        raise HTTPException(status_code=409, detail=f"к счёту привязаны боты {', '.join(f'#{b}' for b in bots)} — "
                                                    f"сначала удалите их или переведите на другой счёт")
    await gateway_call("bitget.drop", account_id=acc.id)
    await db.delete(acc)
    await db.commit()
    return {"ok": True}


@router.get("/{exchange}/{account_id}/state")
async def state(exchange: str, account_id: int, db: AsyncSession = Depends(get_db),
                current_user: User = Depends(get_current_user)):
    """Баланс, открытые позиции и активные ордера счёта. Позиции ботов помечены — их терминал не трогает."""
    acc = await _account(db, current_user, exchange, account_id)   # чужой счёт — 404 до кэша

    async def fetch():
        ex = terminal_for(exchange, acc)
        return await asyncio.wait_for(
            asyncio.gather(ex.wallet_balance(), ex.open_positions(), ex.open_orders()), STATE_TIMEOUT_SEC)

    try:
        bal, pos, orders = await terminal_state_cache.get((exchange, acc.id), fetch)
    except asyncio.TimeoutError:
        raise HTTPException(status_code=504, detail="биржа не ответила")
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
    # ответ биржи общий для всех экранов счёта — не меняем его, а собираем копии
    positions = [{**p, "bot": managed.get((p["symbol"], p["side"]))} for p in pos["positions"]]
    return {
        "account": {"id": acc.id, "name": acc.name, "exchange": exchange,
                    "testnet": bool(getattr(acc, "testnet", False))},
        "balance": bal if bal.get("ok") else None,
        "balance_error": None if bal.get("ok") else bal.get("error"),
        "positions": positions,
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
    payload = {**body.model_dump(), "symbol": req.symbol, "side": req.side, "order_type": req.order_type}
    async with journal(db, current_user, exchange, acc, "place", payload) as j:
        await _guard_or_409(db, current_user, exchange, account_id, req.symbol, req.side)
        j.result = await terminal_for(exchange, acc).place(req)
        return _fail(j.result)


class CancelIn(BaseModel):
    symbol: str


@router.post("/{exchange}/{account_id}/orders/{order_id}/cancel")
async def cancel_order(exchange: str, account_id: int, order_id: str, body: CancelIn, db: AsyncSession = Depends(get_db),
                       current_user: User = Depends(get_current_user)):
    acc = await _account(db, current_user, exchange, account_id)
    payload = {"order_id": order_id, "symbol": _symbol(body.symbol)}
    async with journal(db, current_user, exchange, acc, "cancel", payload) as j:
        j.result = await terminal_for(exchange, acc).cancel(payload["symbol"], order_id)
        return _fail(j.result)


class AmendIn(BaseModel):
    symbol: str
    price: float = Field(..., gt=0)


@router.post("/{exchange}/{account_id}/orders/{order_id}/amend")
async def amend_order(exchange: str, account_id: int, order_id: str, body: AmendIn, db: AsyncSession = Depends(get_db),
                      current_user: User = Depends(get_current_user)):
    acc = await _account(db, current_user, exchange, account_id)
    payload = {"order_id": order_id, "symbol": _symbol(body.symbol), "price": body.price}
    async with journal(db, current_user, exchange, acc, "amend", payload) as j:
        j.result = await terminal_for(exchange, acc).amend_price(payload["symbol"], order_id, body.price)
        return _fail(j.result)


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
    async with journal(db, current_user, exchange, acc, "stops", {**body.model_dump(), "symbol": symbol, "side": side}) as j:
        await _guard_or_409(db, current_user, exchange, account_id, symbol, side)
        ex = terminal_for(exchange, acc)
        mark = await ex.mark_price(symbol)
        if not mark:
            raise HTTPException(status_code=502, detail=f"нет цены {symbol} — у аккаунта нет доступа к счёту?")
        errors = validate_stops(side, mark, body.stop_loss, body.take_profit)
        if errors:
            raise HTTPException(status_code=400, detail="; ".join(errors))
        j.result = await ex.set_stops(symbol, side, body.stop_loss, body.take_profit)
        return _fail(j.result)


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
    payload = {**body.model_dump(), "symbol": symbol, "side": side, "order_type": "limit" if body.price else "market"}
    async with journal(db, current_user, exchange, acc, "close", payload) as j:
        await _guard_or_409(db, current_user, exchange, account_id, symbol, side)
        j.result = await terminal_for(exchange, acc).close(symbol, side, body.fraction, body.price)
        return _fail(j.result)


# ---------- журнал и история ----------

@router.get("/journal")
async def journal_list(exchange: Optional[str] = None, account_id: Optional[int] = None,
                       symbol: Optional[str] = None, limit: int = Query(100, ge=1, le=500),
                       db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Журнал действий терминала, новые сверху."""
    q = select(TerminalAction).where(TerminalAction.user_id == current_user.id)
    if exchange:
        q = q.where(TerminalAction.exchange == exchange)
    if account_id is not None:
        q = q.where(TerminalAction.account_id == account_id)
    if symbol:
        q = q.where(TerminalAction.symbol == _symbol(symbol))
    rows = (await db.execute(q.order_by(TerminalAction.id.desc()).limit(limit))).scalars().all()
    return [{
        "id": r.id, "time": r.created_at.isoformat() if r.created_at else None, "exchange": r.exchange,
        "account_id": r.account_id, "account_name": r.account_name, "action": r.action, "symbol": r.symbol,
        "side": r.side, "order_type": r.order_type, "amount_usdt": r.amount_usdt, "price": r.price,
        "leverage": r.leverage, "stop_loss": r.stop_loss, "take_profit": r.take_profit, "fraction": r.fraction,
        "order_id": r.order_id, "success": r.success, "error": r.error,
        "qty": (r.response or {}).get("qty") if isinstance(r.response, dict) else None,
    } for r in rows]


@router.get("/{exchange}/{account_id}/history")
async def history(exchange: str, account_id: int, days: int = Query(7, ge=1, le=90),
                  db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Закрытые сделки счёта с биржи (Bybit closed-pnl, Bitget history-position): и ручные, и ботов."""
    acc = await _account(db, current_user, exchange, account_id)
    reader = reader_for(exchange, acc, timeout=65)
    if reader is None:
        raise HTTPException(status_code=400, detail="нет ключа чтения счёта — история недоступна")
    try:
        res = await asyncio.wait_for(reader.account_overview(days=days), 60)
    except asyncio.TimeoutError:
        raise HTTPException(status_code=504, detail="биржа не ответила")
    if not res.get("ok"):
        raise HTTPException(status_code=502, detail=res.get("error") or "биржа не отдала историю")
    closed = res["closed"]
    return {"days": days, "closed": closed,
            "total_pnl": round(sum(c["pnl"] for c in closed), 2),
            "wins": sum(1 for c in closed if c["pnl"] > 0), "count": len(closed)}


@router.get("/{exchange}/{account_id}/fills")
async def fills(exchange: str, account_id: int, symbol: str = Query(..., min_length=5, max_length=30),
                days: int = Query(30, ge=1, le=90),
                db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Исполнения по монете с биржи — где купили и где продали, для отметок на графике терминала."""
    acc = await _account(db, current_user, exchange, account_id)
    reader = reader_for(exchange, acc, timeout=65)
    if reader is None:
        raise HTTPException(status_code=400, detail="нет ключа чтения счёта — сделки недоступны")
    try:
        res = await asyncio.wait_for(reader.fills(_symbol(symbol), days=days), 60)
    except asyncio.TimeoutError:
        raise HTTPException(status_code=504, detail="биржа не ответила")
    if not res.get("ok"):
        raise HTTPException(status_code=502, detail=res.get("error") or "биржа не отдала сделки")
    return {"symbol": _symbol(symbol), "days": days, "fills": res["fills"]}


# ---------- скринер ----------

# ---------- монеты биржи и избранное ----------

MAX_FAVORITES = 100
SYMBOL_RE = r"^[A-Z0-9]{2,25}USDT$"


@router.get("/symbols")
async def symbols(exchange: str = Query("bybit"), current_user: User = Depends(get_current_user)):
    """Все USDT-перпы биржи с ценой, изменением за 24 ч и оборотом (кэш: список 6 ч, цены 30 с)."""
    from app.application.market_symbols import EXCHANGES as SYMBOL_EXCHANGES, symbols as load
    if exchange not in SYMBOL_EXCHANGES:
        raise HTTPException(status_code=404, detail=f"Список монет для {exchange} не поддерживается")
    try:
        return await asyncio.wait_for(load(exchange), 20)
    except asyncio.TimeoutError:
        raise HTTPException(status_code=504, detail="Биржа не ответила")


class FavoritesIn(BaseModel):
    symbols: List[str] = Field(default_factory=list, max_length=MAX_FAVORITES)


@router.get("/favorites")
async def favorites(current_user: User = Depends(get_current_user)):
    """Избранные монеты — одни на все биржи (по названию монеты), в порядке добавления."""
    return {"symbols": current_user.terminal_favorites or []}


@router.put("/favorites")
async def save_favorites(body: FavoritesIn, db: AsyncSession = Depends(get_db),
                         current_user: User = Depends(get_current_user)):
    import re
    out: List[str] = []
    for s in body.symbols:
        s = _symbol(s)
        if not re.match(SYMBOL_RE, s):
            raise HTTPException(status_code=422, detail=f"Неверная монета: {s}")
        if s not in out:
            out.append(s)
    user = await db.get(User, current_user.id)
    user.terminal_favorites = out
    await db.commit()
    return {"symbols": out}


@router.get("/screener")
async def screener(current_user: User = Depends(get_current_user)):
    """Волатильные монеты из топ-50 USDT-перпов Bybit по обороту: размер минутной свечи, доля часа
    в дневном обороте, место в дневном диапазоне, режим (PUMPING/DUMPING/TURNING/COOLING). Кэш 60 с."""
    from app.application.screener import scan
    try:
        return await asyncio.wait_for(scan(), 60)
    except asyncio.TimeoutError:
        raise HTTPException(status_code=504, detail="Bybit не ответил")


# ---------- свечи и индикаторы ----------

@router.get("/indicators")
async def indicators_list(current_user: User = Depends(get_current_user)):
    return INDICATORS


@router.get("/candles")
async def candles(symbol: str = Query(..., min_length=5, max_length=30), timeframe: str = Query("15"),
                  bars: int = Query(1000, ge=50, le=MAX_BARS), indicators: str = Query(""),
                  source: str = Query("bybit", pattern="^(bybit|bitget)$"),
                  current_user: User = Depends(get_current_user)):
    """Свечи USDT-перпа (source: bybit или bitget — биржа счёта) + индикаторы по формулам TradingView.
    Индикаторы считаются с прогревом WARMUP_BARS свечей до первой показанной — средние успевают сойтись."""
    sym = _symbol(symbol)
    if timeframe not in TIMEFRAMES:
        raise HTTPException(status_code=400, detail=f"timeframe: один из {sorted(TIMEFRAMES)}")
    iv = INTERVAL_MS[timeframe]
    to_ms = int(time.time() * 1000)
    shown_from = to_ms - bars * iv
    start = shown_from - (WARMUP_BARS * iv if indicators.strip() else 0)
    # общий кэш: закрытые свечи — из Redis, с биржи только хвост (лимит запросов биржи — на IP сервера)
    if source == "bitget":
        fetch = lambda s, e: bitget_klines(sym, timeframe, s, e)  # noqa: E731
    else:
        fetch = lambda s, e: BybitMarketDataAdapter().get_klines_range(sym, timeframe, s, e)  # noqa: E731
    rows = await candle_cache.get_range(source, sym, timeframe, start, to_ms, fetch)
    if not rows:
        raise HTTPException(status_code=404, detail=f"Нет свечей {source.capitalize()} для {sym}")
    lines: List[dict] = []
    if indicators.strip():
        df = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])
        try:
            lines = await asyncio.to_thread(compute, df, indicators)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
    names = {i.split(":")[0].strip().lower() for i in indicators.split(",")}
    if "cvd" in names:
        flow = await candle_cache.get_range("binance_flow", sym, timeframe, shown_from, to_ms,
                                            lambda s, e: binance_flow.taker_klines(sym, timeframe, s, e))
        if flow:
            lines.append({"key": "cvd", "name": "CVD Binance", "pane": "cvd", "color": "#38bdf8",
                          "style": "line", "points": binance_flow.cvd(flow)})
    big: List[dict] = []
    if "big" in names:
        big_trades.touch(sym)
        big = top_per_bar(await big_trades.read(sym, shown_from, to_ms), iv)
    sec = lambda ms: ms // 1000  # noqa: E731
    return {
        "symbol": sym, "timeframe": timeframe, "source": source,
        "candles": [{"time": sec(c["timestamp"]), "open": c["open"], "high": c["high"], "low": c["low"],
                     "close": c["close"], "volume": c["volume"]} for c in rows if c["timestamp"] >= shown_from],
        "indicators": [dict(l, points=[{"time": sec(p["time"]), "value": p["value"]}
                                       for p in l["points"] if p["time"] >= shown_from]) for l in lines],
        # крупные сделки: time — открытие свечи (с), price — средняя цена заявки, usd, buy — покупка по рынку
        "big_trades": [{"time": sec(x["t"] // iv * iv), "price": x["p"], "usd": x["u"], "buy": x["b"]} for x in big],
    }
