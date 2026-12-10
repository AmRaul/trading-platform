"""
Ручной ордер терминала — проверки до отправки на биржу. Чистая логика без I/O.

Ордер открывает или добавляет позицию стороны side (LONG — покупка, SHORT — продажа) по рынку
или лимитом; размер — в USDT номинала (без плеча), SL/TP — абсолютные цены, привязываются к
позиции на бирже. Закрытие — отдельной командой (reduce-only), не через этот ордер.
"""
import os
import re
from dataclasses import dataclass
from typing import List, Optional

SIDES = ("LONG", "SHORT")
ORDER_TYPES = ("market", "limit")
MAX_LEVERAGE = 20
# Предел одного ордера — защита от лишнего нуля; поднять через переменную окружения
MAX_ORDER_USDT = float(os.getenv("TERMINAL_MAX_ORDER_USDT", "5000"))
SYMBOL_RE = re.compile(r"^[A-Z0-9]{1,20}USDT$")
# Лимитный ордер дальше этого от рынка — почти наверняка опечатка
MAX_LIMIT_DISTANCE = 0.5


@dataclass(frozen=True)
class OrderRequest:
    symbol: str
    side: str                       # LONG | SHORT — сторона позиции
    order_type: str                 # market | limit
    amount_usdt: float              # номинал позиции, USDT
    leverage: int = 3
    price: Optional[float] = None   # только для limit
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None
    client_id: Optional[str] = None  # повтор с тем же id биржа отклонит — защита от двойной отправки


def _stops_errors(side: str, ref: float, stop_loss: Optional[float], take_profit: Optional[float],
                  ref_name: str) -> List[str]:
    errors = []
    long = side == "LONG"
    if stop_loss is not None:
        if stop_loss <= 0:
            errors.append("стоп должен быть больше нуля")
        elif long and stop_loss >= ref:
            errors.append(f"стоп лонга должен быть ниже {ref_name} ({ref})")
        elif not long and stop_loss <= ref:
            errors.append(f"стоп шорта должен быть выше {ref_name} ({ref})")
    if take_profit is not None:
        if take_profit <= 0:
            errors.append("тейк должен быть больше нуля")
        elif long and take_profit <= ref:
            errors.append(f"тейк лонга должен быть выше {ref_name} ({ref})")
        elif not long and take_profit >= ref:
            errors.append(f"тейк шорта должен быть ниже {ref_name} ({ref})")
    return errors


def validate_order(req: OrderRequest, last_price: float) -> List[str]:
    """Список ошибок; пустой — ордер можно отправлять."""
    errors = []
    if not SYMBOL_RE.match(req.symbol):
        errors.append(f"монета {req.symbol!r}: нужен USDT-перп, например BTCUSDT")
    if req.side not in SIDES:
        errors.append("сторона: LONG или SHORT")
    if req.order_type not in ORDER_TYPES:
        errors.append("тип ордера: market или limit")
    if not req.amount_usdt or req.amount_usdt <= 0:
        errors.append("размер должен быть больше нуля")
    elif req.amount_usdt > MAX_ORDER_USDT:
        errors.append(f"размер {req.amount_usdt:.0f} USDT больше предела одного ордера {MAX_ORDER_USDT:.0f} USDT")
    if not 1 <= int(req.leverage) <= MAX_LEVERAGE:
        errors.append(f"плечо от 1 до {MAX_LEVERAGE}")
    if errors:
        return errors

    ref, ref_name = last_price, "текущей цены"
    if req.order_type == "limit":
        if not req.price or req.price <= 0:
            return ["у лимитного ордера нужна цена"]
        if abs(req.price - last_price) / last_price > MAX_LIMIT_DISTANCE:
            return [f"цена {req.price} дальше 50% от рынка ({last_price}) — проверьте цену"]
        ref, ref_name = req.price, "цены ордера"
    return _stops_errors(req.side, ref, req.stop_loss, req.take_profit, ref_name)


def validate_stops(side: str, mark_price: float, stop_loss: Optional[float],
                   take_profit: Optional[float]) -> List[str]:
    """SL/TP открытой позиции относительно текущей mark-цены. None — не менять, 0 — снять."""
    if side not in SIDES:
        return ["сторона: LONG или SHORT"]
    sl = stop_loss if stop_loss else None
    tp = take_profit if take_profit else None
    return _stops_errors(side, mark_price, sl, tp, "текущей цены")
