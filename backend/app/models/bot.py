from sqlalchemy import Column, Integer, String, Boolean, JSON, DateTime, Float, ForeignKey
from sqlalchemy.sql import func
from app.core.database import Base


class Bot(Base):
    __tablename__ = "bots"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    exchange = Column(String, default="cryptorg", nullable=False)  # cryptorg | bybit | bitget | paper (бумажная торговля)
    account_id = Column(Integer, ForeignKey("cryptorg_accounts.id"), nullable=True)
    bybit_account_id = Column(Integer, ForeignKey("bybit_accounts.id"), nullable=True)
    exchange_account_id = Column(Integer, ForeignKey("exchange_accounts.id"), nullable=True)  # bitget
    name = Column(String, nullable=False)
    symbol = Column(String, nullable=False, index=True)  # e.g. BTCUSDT
    side = Column(String, nullable=False)  # LONG or SHORT; straddle — NEUTRAL

    config = Column(JSON, nullable=False)

    # State
    state = Column(String, default="IDLE")  # IDLE, WAITING, ENTRY, PYRAMIDING, EXIT
    is_active = Column(Boolean, default=False)
    limit_entry_price = Column(Float, nullable=True)
    # Состояние конструкции straddle (StraddleState.to_dict) — переживает рестарт бэкенда
    runtime_state = Column(JSON, nullable=True)
    # Комплект бумажного форвард-теста "<комплект>/<часть>" (app/domain/forward_test.py); None — вне теста
    forward_test = Column(String, nullable=True)

    # Stats
    total_pnl = Column(Float, default=0.0)

    # Timestamps
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), onupdate=func.now())
    started_at = Column(DateTime(timezone=True), nullable=True)
    stopped_at = Column(DateTime(timezone=True), nullable=True)
