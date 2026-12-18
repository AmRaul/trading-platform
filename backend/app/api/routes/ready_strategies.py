from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List
from app.core.database import get_db
from app.models import User, Bot
from app.api.deps import get_current_user
from app.api.routes.bots import validate_bot_accounts
from app.domain.ready_strategies.catalog import ReadyStrategy, list_strategies, get_strategy
from app.schemas.bot import StrategyConfig, BotResponse
from app.schemas.ready_strategy import ReadyStrategyListItem, ReadyStrategyDetail, LaunchRequest

router = APIRouter()


def _base(s: ReadyStrategy) -> dict:
    return {
        "slug": s.slug,
        "name": s.name,
        "summary": s.summary,
        "symbol": s.symbol,
        "symbols": [leg.symbol for leg in s.launch_legs],
        "side": s.side,
        "timeframe": s.timeframe,
        "launch_available": s.launch_available,
    }


# Каталог и карточки открыты без входа (витрина kandle.tech/ready-strategies): там только описание
# стратегий, пресеты и бэктесты. Запуск — только с входом.
@router.get("/", response_model=List[ReadyStrategyListItem])
async def get_ready_strategies():
    return [
        {**_base(s), "variants": [
            {"key": v.key, "name": v.name, "metrics": v.backtest()["metrics"]} for v in s.variants
        ]}
        for s in list_strategies()
    ]


@router.get("/{slug}", response_model=ReadyStrategyDetail)
async def get_ready_strategy(slug: str):
    s = get_strategy(slug)
    if not s:
        raise HTTPException(status_code=404, detail="Strategy not found")
    return {
        **_base(s),
        "description": s.description,
        "entry_rules": s.entry_rules,
        "exit_rules": s.exit_rules,
        "risk_notes": s.risk_notes,
        "backtest_assumptions": s.backtest_assumptions,
        "launch_blockers": s.launch_blockers,
        "legs": [{"symbol": leg.symbol, "preset_overrides": leg.preset_overrides} for leg in s.launch_legs],
        "variants": [
            {
                "key": v.key,
                "name": v.name,
                "description": v.description,
                "first_order_pct_of_deposit": v.first_order_pct_of_deposit,
                "risk_pct_of_deposit": v.risk_pct_of_deposit,
                "bot_preset": s.variant_preset(v),
                "backtest": v.backtest(),
            }
            for v in s.variants
        ],
    }


@router.post("/{slug}/launch", response_model=List[BotResponse])
async def launch_ready_strategy(
    slug: str,
    request: LaunchRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Запуск в один клик: создаёт по боту на каждую монету стратегии из пресета
    варианта и сразу ставит их в ожидание сигнала входа (state SIGNAL)."""
    s = get_strategy(slug)
    if not s:
        raise HTTPException(status_code=404, detail="Strategy not found")
    if not s.launch_available:
        raise HTTPException(status_code=400, detail="; ".join(s.launch_blockers))
    variant = next((v for v in s.variants if v.key == request.variant_key), None)
    if not variant:
        raise HTTPException(status_code=404, detail="Variant not found")

    await validate_bot_accounts(
        db, current_user, request.exchange, request.account_id, request.bybit_account_id,
        request.exchange_account_id,
    )
    if request.exchange == "cryptorg" and request.account_id is None:
        raise HTTPException(status_code=400, detail="exchange=cryptorg requires account_id")
    from app.api.routes.me import ensure_bot_capacity
    await ensure_bot_capacity(db, current_user, adding=len(s.launch_legs))

    entry_size = round(request.deposit_usdt * variant.first_order_pct_of_deposit / 100, 2)
    basket = s.bot_preset.get("bot_type") == "basket"
    if basket and request.exchange != "paper":
        raise HTTPException(status_code=400, detail="Корзина пока запускается только в бумажном режиме (paper)")
    multi = len(s.launch_legs) > 1
    bots = []
    for leg in s.launch_legs:
        try:
            preset = {**s.variant_preset(variant, leg), "entry_size_usdt": entry_size}
            if variant.risk_pct_of_deposit and preset.get("entry_signal"):
                # размер из риска: стоп сделки стоит risk_pct_of_deposit % депозита
                preset["entry_signal"] = {**preset["entry_signal"], "risk_per_trade_usdt":
                                          round(request.deposit_usdt * variant.risk_pct_of_deposit / 100, 2)}
            config = StrategyConfig(**preset)
        except ValidationError as e:
            raise HTTPException(
                status_code=400,
                detail=f"Первый ордер {entry_size} USDT вне допустимых границ: "
                       + "; ".join(err["msg"] for err in e.errors()),
            )
        bots.append(Bot(
            user_id=current_user.id,
            exchange=request.exchange,
            account_id=request.account_id if request.exchange == "cryptorg" else None,
            bybit_account_id=request.bybit_account_id if request.exchange == "bybit" else None,
            exchange_account_id=request.exchange_account_id if request.exchange == "bitget" else None,
            name=f"{s.name} · {variant.name}" + (f" · {leg.symbol}" if multi else ""),
            symbol=leg.symbol,
            side=s.side,
            config=config.model_dump(),
            # корзину собирает BasketScheduler в ближайшую минуту (next_rebalance_ms = 0)
            state="BASKET" if basket else "SIGNAL",
            runtime_state={"next_rebalance_ms": 0, "rebalances": 0} if basket else None,
            started_at=datetime.utcnow() if basket else None,
            is_active=False,
            forward_test=variant.paper_forward_test if request.exchange == "paper" else None,
        ))

    for bot in bots:
        db.add(bot)
    await db.commit()
    for bot in bots:
        await db.refresh(bot)
    return bots
