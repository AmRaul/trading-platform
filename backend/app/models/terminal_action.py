from sqlalchemy import JSON, Boolean, Column, DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.sql import func

from app.core.database import Base


class TerminalAction(Base):
    """Журнал терминала: каждое ручное действие на бирже — что отправили и что ответила биржа.
    Пишется и при отказе (проверка, бот ведёт позицию, ошибка биржи): журнал — это все попытки."""
    __tablename__ = "terminal_actions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    exchange = Column(String, nullable=False)          # bybit | cryptorg
    account_id = Column(Integer, nullable=False)
    account_name = Column(String, nullable=True)
    action = Column(String, nullable=False)            # place | cancel | amend | stops | close
    symbol = Column(String, nullable=True, index=True)
    side = Column(String, nullable=True)               # LONG | SHORT — сторона позиции
    order_type = Column(String, nullable=True)         # market | limit
    amount_usdt = Column(Float, nullable=True)
    price = Column(Float, nullable=True)
    leverage = Column(Integer, nullable=True)
    stop_loss = Column(Float, nullable=True)
    take_profit = Column(Float, nullable=True)
    fraction = Column(Float, nullable=True)
    order_id = Column(String, nullable=True)           # ордер на бирже (свой или тот, что отменили/перенесли)
    client_id = Column(String, nullable=True)
    success = Column(Boolean, nullable=False)
    error = Column(String, nullable=True)
    request = Column(JSON, nullable=True)
    response = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)
