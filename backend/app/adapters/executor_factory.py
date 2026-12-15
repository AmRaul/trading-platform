from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.bitget_executor import bitget_adapter
from app.adapters.bybit_executor import BybitExecutorAdapter
from app.adapters.cryptorg_executor import CryptorgExecutorAdapter
from app.adapters.paper_executor import PaperExecutorAdapter
from app.core.encryption import decrypt
from app.models import Bot, User
from app.models.bybit_account import BybitAccount
from app.models.cryptorg_account import CryptorgAccount
from app.models.exchange_account import ExchangeAccount
from app.ports.exchange_executor import ExchangeExecutor
from app.services.cryptorg import get_cryptorg_client


async def build_executor(bot: Bot, db: AsyncSession) -> ExchangeExecutor:
    """Исполнитель для площадки бота (bot.exchange): bybit | bitget | paper | cryptorg.
    Use cases зависят только от порта ExchangeExecutor, поэтому выбор
    адаптера живёт здесь — в одном месте для движка и API-роутов."""
    if bot.exchange == "paper":
        return PaperExecutorAdapter()

    if bot.exchange == "bybit":
        if not bot.bybit_account_id:
            raise ValueError(f"Bot {bot.id} has exchange=bybit but no bybit_account_id")
        result = await db.execute(select(BybitAccount).where(BybitAccount.id == bot.bybit_account_id))
        account = result.scalar_one_or_none()
        if not account:
            raise ValueError(f"Bot {bot.id} bybit_account_id={bot.bybit_account_id} not found")
        return BybitExecutorAdapter(
            api_key=decrypt(account.api_key),
            api_secret=decrypt(account.api_secret),
            testnet=account.testnet,
            # режим монеты узнаётся с биржи; это — режим, пока узнать не удалось
            # (straddle держит LONG и SHORT по монете одновременно, ему нужен хедж)
            hedge=(bot.config or {}).get("bot_type") == "straddle",
        )

    if bot.exchange == "bitget":
        if not bot.exchange_account_id:
            raise ValueError(f"Bot {bot.id} has exchange=bitget but no exchange_account_id")
        acc = (await db.execute(select(ExchangeAccount).where(
            ExchangeAccount.id == bot.exchange_account_id, ExchangeAccount.exchange == "bitget"))).scalar_one_or_none()
        if not acc:
            raise ValueError(f"Bot {bot.id} exchange_account_id={bot.exchange_account_id} not found")
        return bitget_adapter(acc)

    account = None
    if bot.account_id:
        result = await db.execute(select(CryptorgAccount).where(CryptorgAccount.id == bot.account_id))
        account = result.scalar_one_or_none()
    if account is None and not await _owned_by_admin(bot, db):
        # общий адрес Cryptorg из настроек сервера (CRYPTORG_WEBHOOK_URL) — счёт владельца платформы:
        # бот другого пользователя без своего счёта торговал бы чужими деньгами
        raise ValueError(f"Bot {bot.id} has exchange=cryptorg but no account of its owner")
    return CryptorgExecutorAdapter(get_cryptorg_client(account), reader=cryptorg_reader(account))


async def _owned_by_admin(bot: Bot, db: AsyncSession) -> bool:
    from app.api.deps import is_admin
    owner = await db.get(User, bot.user_id) if bot.user_id else None
    return owner is not None and is_admin(owner)


def cryptorg_reader(account: Optional[CryptorgAccount]) -> Optional[BybitExecutorAdapter]:
    """Чтение позиций счёта Cryptorg «Bybit-ликвидность» через API Bybit.
    Ключ выпускается в Cryptorg (раздел API-ключей счёта), хватает «только чтение».
    Нет ключа — None: Cryptorg работает вслепую, без подтверждения ордеров."""
    if not account or not account.api_key or not account.api_secret:
        return None
    return BybitExecutorAdapter(api_key=decrypt(account.api_key), api_secret=decrypt(account.api_secret))
