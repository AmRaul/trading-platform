from sqlalchemy import Column, DateTime, ForeignKey, Integer, String
from sqlalchemy.sql import func

from app.core.database import Base


class ExchangeAccount(Base):
    """Счёт на бирже, подключённой через ccxt (сейчас Bitget) — для терминала.
    Bybit и Cryptorg — в своих таблицах (у них боты). Ключи и passphrase шифруются (ENCRYPTION_KEY)."""
    __tablename__ = "exchange_accounts"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    exchange = Column(String, nullable=False)          # bitget
    name = Column(String, nullable=False)
    api_key = Column(String, nullable=False)
    api_secret = Column(String, nullable=False)
    passphrase = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
