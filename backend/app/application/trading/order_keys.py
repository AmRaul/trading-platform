"""Ключи ордеров против дублей, когда биржа не ответила на ордер.

Каждый вход и добор уходит на биржу со своим ключом (Bybit orderLinkId, Bitget clientOid).
Нет ответа — исполнитель ищет ордер по ключу и не отправляет его заново. Не нашёл — исход
неизвестен (`uncertain`). Тогда ключ сохраняется, а перед следующей попыткой ордер ищется по
нему ещё раз: если он исполнился, сделка записывается, а новый ордер не отправляется.

- добор: ключ держит движок бота (StrategyEngine._add_key), пока исход неизвестен;
- вход: ключ лежит в bot.runtime_state["entry_key"] — вход идёт через разные экземпляры движка
  (ручной, лимитный, по сигналу).

Исполнители без ключей (paper, Cryptorg — у него своя сверка позиции до и после) этого не умеют:
supports_client_id у них нет.
"""
import secrets
from typing import Any, Dict, Optional

ENTRY_KEY = "entry_key"


def supports(executor: Any) -> bool:
    return getattr(executor, "supports_client_id", False) is True


def entry_key(bot_id: int) -> str:
    return f"kb{bot_id}e{secrets.token_hex(6)}"


def add_key(bot_id: int, position_id: Optional[int], order_number: int) -> str:
    return f"kb{bot_id}p{position_id or 0}n{order_number}x{secrets.token_hex(3)}"


def pending_entry(bot) -> Optional[str]:
    return ((getattr(bot, "runtime_state", None) or {}).get(ENTRY_KEY) or None)


def set_pending_entry(bot, key: Optional[str]) -> None:
    """runtime_state — JSON-колонка: присваиваем новый словарь, иначе SQLAlchemy изменение не заметит."""
    state: Dict = dict(getattr(bot, "runtime_state", None) or {})
    if key:
        state[ENTRY_KEY] = key
    else:
        state.pop(ENTRY_KEY, None)
    bot.runtime_state = state or None
