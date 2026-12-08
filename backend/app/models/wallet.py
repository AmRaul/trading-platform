from sqlalchemy import Column, DateTime, ForeignKey, Integer, String
from sqlalchemy.sql import func

from app.core.database import Base


class Wallet(Base):
    """Кошелёк пользователя (EVM-адрес, например MetaMask) — только чтение балансов по сетям.
    Ключей нет: адрес публичный, балансы берутся из публичных RPC."""
    __tablename__ = "wallets"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    address = Column(String, nullable=False)  # 0x… в нижнем регистре
    created_at = Column(DateTime(timezone=True), server_default=func.now())
