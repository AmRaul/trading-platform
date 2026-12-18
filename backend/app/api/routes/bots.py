from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_
from typing import List, Optional
from app.core.database import get_db
from app.models import User, Bot, Position, Order, Trade
from app.models.cryptorg_account import CryptorgAccount
from app.models.bybit_account import BybitAccount
from app.models.exchange_account import ExchangeAccount
from app.schemas.bot import BotCreate, BotUpdate, BotResponse, OpenPositionData
from app.api.deps import get_current_user, is_admin
from app.core.redis import get_position_state

router = APIRouter()


@router.get("/", response_model=List[BotResponse])
async def get_bots(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """Get all bots"""
    result = await db.execute(
        select(Bot).where(Bot.user_id == current_user.id).order_by(Bot.created_at.desc())
    )
    bots = result.scalars().all()

    # Fetch open positions for active bots
    active_bot_ids = [b.id for b in bots if b.state != "IDLE"]
    positions_by_bot = {}
    if active_bot_ids:
        pos_result = await db.execute(
            select(Position).where(
                and_(
                    Position.bot_id.in_(active_bot_ids),
                    Position.is_open == True
                )
            )
        )
        for pos in pos_result.scalars().all():
            positions_by_bot[pos.bot_id] = pos

    # Get live state per bot from Redis — all calls in parallel.
    # handle_price_update.py only commits unrealized_pnl/current_sl to
    # Postgres on the next entry/pyramiding/close, so reading straight from
    # the DB shows stale ($0.00) values between those events; Redis already
    # gets a fresh write on every price tick.
    import asyncio as _asyncio

    async def _get_live_state(bot_id: int, pos: any):
        redis_state = await get_position_state(str(bot_id))
        last_order_price = None
        if redis_state and redis_state.get("last_order_price"):
            last_order_price = redis_state["last_order_price"]
        else:
            order_result = await db.execute(
                select(Order.price)
                .where(and_(Order.position_id == pos.id, Order.status == "FILLED"))
                .order_by(Order.order_number.desc())
                .limit(1)
            )
            last_order_price = order_result.scalar_one_or_none()
        return bot_id, last_order_price, redis_state

    results = await _asyncio.gather(*[_get_live_state(bid, pos) for bid, pos in positions_by_bot.items()])
    last_order_prices = {bid: price for bid, price, _ in results}
    live_states = {bid: state for bid, _, state in results if state}

    # Straddle может ждать хода без позиции — живое состояние конструкции берём из Redis отдельно
    straddle_ids = [b.id for b in bots if b.state in ("STRADDLE", "BASKET") and b.id not in live_states]
    straddle_live = await _asyncio.gather(*[get_position_state(str(bid)) for bid in straddle_ids])
    live_states.update({bid: st for bid, st in zip(straddle_ids, straddle_live) if st})

    # Assemble response with open_position
    response = []
    for bot in bots:
        bot_type = (bot.config or {}).get("bot_type")
        # у корзины много ног — одной «открытой позиции» нет, ноги — в basket.legs
        pos = positions_by_bot.get(bot.id) if bot_type != "basket" else None
        open_position = None
        if pos:
            live = live_states.get(bot.id, {})
            open_position = OpenPositionData(
                id=pos.id,
                average_price=pos.average_price,
                current_sl=live.get("current_sl", pos.current_sl),
                total_size=pos.total_size,
                order_count=pos.order_count,
                unrealized_pnl=live.get("unrealized_pnl", pos.unrealized_pnl or 0.0),
                last_order_price=last_order_prices.get(bot.id),
                opened_at=pos.opened_at,
            )
        response.append(BotResponse(
            id=bot.id,
            name=bot.name,
            symbol=bot.symbol,
            side=bot.side,
            config=bot.config,
            state=bot.state,
            is_active=bot.is_active,
            total_pnl=bot.total_pnl,
            exchange=bot.exchange,
            account_id=bot.account_id,
            bybit_account_id=bot.bybit_account_id,
            exchange_account_id=bot.exchange_account_id,
            limit_entry_price=bot.limit_entry_price,
            forward_test=bot.forward_test,
            straddle=(live_states.get(bot.id, {}).get("straddle") or bot.runtime_state)
            if bot_type == "straddle" else None,
            basket=(live_states.get(bot.id, {}).get("basket") or bot.runtime_state)
            if bot_type == "basket" else None,
            created_at=bot.created_at,
            started_at=bot.started_at,
            open_position=open_position,
        ))

    return response


@router.get("/{bot_id}", response_model=BotResponse)
async def get_bot(
    bot_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """Get single bot"""
    result = await db.execute(
        select(Bot).where(Bot.id == bot_id, Bot.user_id == current_user.id)
    )
    bot = result.scalar_one_or_none()

    if not bot:
        raise HTTPException(status_code=404, detail="Bot not found")

    return bot


async def validate_bot_accounts(
    db: AsyncSession,
    user: User,
    exchange: str,
    account_id: Optional[int],
    bybit_account_id: Optional[int],
    exchange_account_id: Optional[int] = None,
) -> None:
    """Аккаунты бота должны принадлежать пользователю; bybit требует bybit_account_id,
    bitget — exchange_account_id (счёт Bitget из терминала)."""
    if account_id is not None:
        acc_result = await db.execute(
            select(CryptorgAccount).where(
                CryptorgAccount.id == account_id,
                CryptorgAccount.user_id == user.id,
            )
        )
        if not acc_result.scalar_one_or_none():
            raise HTTPException(status_code=404, detail="Account not found")

    if bybit_account_id is not None:
        bybit_acc_result = await db.execute(
            select(BybitAccount).where(
                BybitAccount.id == bybit_account_id,
                BybitAccount.user_id == user.id,
            )
        )
        if not bybit_acc_result.scalar_one_or_none():
            raise HTTPException(status_code=404, detail="Bybit account not found")

    if exchange_account_id is not None:
        await _check_bitget_account(db, user, exchange_account_id)

    if exchange == "bybit" and bybit_account_id is None:
        raise HTTPException(status_code=400, detail="exchange=bybit requires bybit_account_id")
    if exchange == "bitget" and exchange_account_id is None:
        raise HTTPException(status_code=400, detail="exchange=bitget requires exchange_account_id")
    require_cryptorg_account(user, exchange, account_id)


def require_cryptorg_account(user: User, exchange: str, account_id: Optional[int]) -> None:
    """Бот Cryptorg без своего счёта торгует через общий адрес из настроек сервера — счёт
    владельца платформы. Это можно только самому владельцу (админу)."""
    if exchange == "cryptorg" and account_id is None and not is_admin(user):
        raise HTTPException(status_code=400, detail="Для Cryptorg выберите свой счёт Cryptorg")


async def _check_bitget_account(db: AsyncSession, user: User, account_id: int) -> None:
    acc = (await db.execute(select(ExchangeAccount).where(
        ExchangeAccount.id == account_id, ExchangeAccount.user_id == user.id,
        ExchangeAccount.exchange == "bitget"))).scalar_one_or_none()
    if not acc:
        raise HTTPException(status_code=404, detail="Bitget account not found")


@router.post("/", response_model=BotResponse)
async def create_bot(
    bot_data: BotCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """Create new bot"""
    from app.api.routes.me import ensure_bot_capacity
    await ensure_bot_capacity(db, current_user)
    await validate_bot_accounts(
        db, current_user, bot_data.exchange, bot_data.account_id, bot_data.bybit_account_id,
        bot_data.exchange_account_id,
    )

    bot = Bot(
        user_id=current_user.id,
        exchange=bot_data.exchange,
        account_id=bot_data.account_id,
        bybit_account_id=bot_data.bybit_account_id,
        exchange_account_id=bot_data.exchange_account_id,
        name=bot_data.name,
        symbol=bot_data.symbol,
        side=bot_data.side,
        config=bot_data.config.model_dump(),
        state="IDLE",
        is_active=False
    )

    db.add(bot)
    await db.commit()
    await db.refresh(bot)

    return bot


@router.patch("/{bot_id}", response_model=BotResponse)
async def update_bot(
    bot_id: int,
    bot_data: BotUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """Update bot"""
    result = await db.execute(
        select(Bot).where(Bot.id == bot_id, Bot.user_id == current_user.id)
    )
    bot = result.scalar_one_or_none()

    if not bot:
        raise HTTPException(status_code=404, detail="Bot not found")

    was_basket = (bot.config or {}).get("bot_type") == "basket"
    is_basket = bot_data.config is not None and bot_data.config.bot_type == "basket"
    if bot_data.config is not None and (was_basket != is_basket or (is_basket and not bot_data.config.basket)):
        raise HTTPException(status_code=400, detail="Корзину нельзя превратить в другой тип бота и обратно, "
                                                    "а её монеты задаются только в config.basket")
    if was_basket and bot_data.side not in (None, "NEUTRAL"):
        raise HTTPException(status_code=400, detail="Корзина держит обе стороны: side только NEUTRAL")

    if bot_data.name is not None:
        bot.name = bot_data.name

    if bot_data.side is not None:
        bot.side = bot_data.side

    if bot_data.symbol is not None:
        bot.symbol = bot_data.symbol

    if bot_data.config is not None:
        bot.config = bot_data.config.model_dump()

    if bot_data.is_active is not None:
        bot.is_active = bot_data.is_active

    if 'forward_test' in bot_data.model_fields_set:
        bot.forward_test = bot_data.forward_test or None

    from app.services import trader_commands
    await trader_commands.send("bot_updated", bot.id, wait=False)  # имя/сетка в уведомлениях — свежие

    # account_id uses model_fields_set (not `is not None`) so an explicit
    # null in the request body actually detaches the account — the frontend
    # sends account_id: null for "— Без аккаунта —" and expects it to stick.
    if 'account_id' in bot_data.model_fields_set:
        if bot_data.account_id is not None:
            acc_result = await db.execute(
                select(CryptorgAccount).where(
                    CryptorgAccount.id == bot_data.account_id,
                    CryptorgAccount.user_id == current_user.id,
                )
            )
            if not acc_result.scalar_one_or_none():
                raise HTTPException(status_code=404, detail="Account not found")
        bot.account_id = bot_data.account_id

    if 'bybit_account_id' in bot_data.model_fields_set:
        if bot_data.bybit_account_id is not None:
            bybit_acc_result = await db.execute(
                select(BybitAccount).where(
                    BybitAccount.id == bot_data.bybit_account_id,
                    BybitAccount.user_id == current_user.id,
                )
            )
            if not bybit_acc_result.scalar_one_or_none():
                raise HTTPException(status_code=404, detail="Bybit account not found")
        bot.bybit_account_id = bot_data.bybit_account_id

    if 'exchange_account_id' in bot_data.model_fields_set:
        if bot_data.exchange_account_id is not None:
            await _check_bitget_account(db, current_user, bot_data.exchange_account_id)
        bot.exchange_account_id = bot_data.exchange_account_id

    if bot_data.exchange is not None:
        bot.exchange = bot_data.exchange

    if bot.exchange == "bybit" and bot.bybit_account_id is None:
        raise HTTPException(status_code=400, detail="exchange=bybit requires bybit_account_id")
    if bot.exchange == "bitget" and bot.exchange_account_id is None:
        raise HTTPException(status_code=400, detail="exchange=bitget requires exchange_account_id")
    require_cryptorg_account(current_user, bot.exchange, bot.account_id)

    await db.commit()
    await db.refresh(bot)

    return bot


@router.delete("/{bot_id}")
async def delete_bot(
    bot_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """Delete bot"""
    result = await db.execute(
        select(Bot).where(Bot.id == bot_id, Bot.user_id == current_user.id)
    )
    bot = result.scalar_one_or_none()

    if not bot:
        raise HTTPException(status_code=404, detail="Bot not found")

    # живой движок бота (если он в позиции или ждёт цену) — остановить в trader
    from app.services import trader_commands
    await trader_commands.send("bot_deleted", bot_id, wait=False)

    # Delete child records in order: orders → trades → positions → bot
    orders = await db.execute(select(Order).where(Order.bot_id == bot_id))
    for order in orders.scalars().all():
        await db.delete(order)
    await db.flush()

    trades = await db.execute(select(Trade).where(Trade.bot_id == bot_id))
    for trade in trades.scalars().all():
        await db.delete(trade)
    await db.flush()

    positions = await db.execute(select(Position).where(Position.bot_id == bot_id))
    for position in positions.scalars().all():
        await db.delete(position)
    await db.flush()

    await db.delete(bot)
    await db.commit()

    return {"success": True}
