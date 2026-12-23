"""Операции шлюза бирж — всё, где нужен расшифрованный ключ биржи, а просит api.

api открыт в интернет и ключа шифрования не держит: взлом сайта не раскрывает ключи бирж.
Шлюз (ROLE=gateway) наружу не смотрит, держит ENCRYPTION_KEY и выполняет только то, что здесь:
- adapter.call — метод из белого списка над адаптером счёта; счёт шлюз берёт из базы сам
  и сверяет владельца (api присылает id счёта и пользователя, а не ключи);
- keys.prepare — проверить права нового ключа (с учётом уже сохранённого) и зашифровать его;
- keys.tails — последние символы ключа/вебхука для подсказок в списках счетов;
- bitget.drop, stream.hold — служебное.
Расшифрованные ключи из шлюза не выходят: в ответах — результаты бирж, шифртекст и хвосты.
"""
import asyncio
import dataclasses
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Dict, Optional

from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.core.encryption import decrypt, encrypt


class OpError(Exception):
    """Ошибка операции с кодом: api превращает её в понятный ответ."""
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


# Методы адаптеров, которые api может вызвать. Ничего, что возвращает ключ или клиента.
WHITELIST = {
    "terminal": {"wallet_balance", "open_positions", "open_orders", "place", "cancel", "amend_price",
                 "mark_price", "set_stops", "close"},
    "reader": {"wallet_balance", "open_positions", "other_wallets", "check_key", "account_overview", "fills"},
    "bot": {"update_stop_and_tp"},
}

# Таблицы, к которым относятся ключи
def _models():
    from app.models.bybit_account import BybitAccount
    from app.models.cryptorg_account import CryptorgAccount
    from app.models.exchange_account import ExchangeAccount
    from app.models.user_credential import UserCredential
    return {"bybit": BybitAccount, "cryptorg": CryptorgAccount, "bitget": ExchangeAccount,
            "credential": UserCredential}


def jsonable(value: Any) -> Any:
    """Ответ адаптера → JSON (dataclass, даты, Decimal, множества)."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return jsonable(dataclasses.asdict(value))
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [jsonable(v) for v in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value


async def _load(db, exchange: str, account_id: int, user_id: int):
    model = _models().get(exchange)
    if model is None:
        raise OpError("not_found", f"неизвестная биржа {exchange!r}")
    q = select(model).where(model.id == account_id, model.user_id == user_id)
    if exchange == "bitget":
        q = q.where(model.exchange == "bitget")
    acc = (await db.execute(q)).scalar_one_or_none()
    if acc is None:
        raise OpError("not_found", "Аккаунт не найден")
    return acc


def build_terminal(exchange: str, account):
    """Адаптер терминала для счёта (раньше — terminal_for в роуте)."""
    from app.adapters.bitget_executor import bitget_adapter
    from app.adapters.bybit_terminal import BybitTerminalAdapter
    from app.adapters.cryptorg_executor import CryptorgExecutorAdapter
    from app.adapters.cryptorg_terminal import CryptorgTerminalAdapter
    from app.adapters.executor_factory import cryptorg_reader
    from app.services.cryptorg import get_cryptorg_client
    if exchange == "bitget":
        return bitget_adapter(account)  # тот же клиент, что у ботов этого счёта
    if exchange == "bybit":
        return BybitTerminalAdapter(api_key=decrypt(account.api_key), api_secret=decrypt(account.api_secret),
                                    testnet=account.testnet)
    reader = None
    if account.api_key and account.api_secret:
        reader = BybitTerminalAdapter(api_key=decrypt(account.api_key), api_secret=decrypt(account.api_secret))
    return CryptorgTerminalAdapter(CryptorgExecutorAdapter(get_cryptorg_client(account),
                                                           reader=cryptorg_reader(account)), reader)


def build_reader(exchange: str, account):
    """Чтение счёта (баланс, позиции, история, проверка ключа)."""
    from app.adapters.bitget_executor import bitget_adapter
    from app.adapters.bybit_executor import BybitExecutorAdapter
    from app.adapters.executor_factory import cryptorg_reader
    if exchange == "bybit":
        return BybitExecutorAdapter(api_key=decrypt(account.api_key), api_secret=decrypt(account.api_secret),
                                    testnet=account.testnet)
    if exchange == "bitget":
        return bitget_adapter(account)
    reader = cryptorg_reader(account)
    if reader is None:
        raise OpError("no_reader", "нет ключа Bybit «только чтение» — счёт не виден")
    return reader


def _decode_args(method: str, args: list) -> list:
    if method == "place" and args and isinstance(args[0], dict):
        from app.domain.terminal.orders import OrderRequest
        return [OrderRequest(**args[0]), *args[1:]]
    return args


async def adapter_call(kind: str, exchange: str, account_id: Optional[int], user_id: int, method: str,
                       args: list, kwargs: dict, bot_id: Optional[int] = None) -> Any:
    if method not in WHITELIST.get(kind, ()):
        raise OpError("forbidden", f"{kind}.{method} не разрешён")
    async with AsyncSessionLocal() as db:
        if kind == "bot":
            from app.adapters.executor_factory import build_executor
            from app.models import Bot
            bot = await db.get(Bot, bot_id)
            if bot is None or bot.user_id != user_id:
                raise OpError("not_found", "Бот не найден")
            target = await build_executor(bot, db)
        else:
            acc = await _load(db, exchange, account_id, user_id)
            target = build_terminal(exchange, acc) if kind == "terminal" else build_reader(exchange, acc)
    return jsonable(await getattr(target, method)(*_decode_args(method, args), **kwargs))


# ---------- ключи ----------

TAIL_FIELDS = ("api_key", "webhook_url")


def _tail(value: Optional[str]) -> str:
    return (value or "")[-8:]


async def keys_prepare(exchange: str, user_id: int, values: Dict[str, Optional[str]],
                       account_id: Optional[int] = None, testnet: Optional[bool] = None,
                       check: bool = True) -> dict:
    """Новый или изменённый ключ: проверить права у биржи (bybit, ключ Bybit у cryptorg, bitget) и
    зашифровать. values — только присланные поля (None — не менять). Для проверки берётся итоговый
    ключ: новое поле или уже сохранённое (его расшифровывает только шлюз).
    Ответ: {refusal, sealed: {поле: шифртекст}, tails: {поле: хвост}}; refusal — текст отказа."""
    from app.application.key_check import bybit_key_refusal
    sent = {k: v.strip() for k, v in values.items() if v is not None}
    current: Dict[str, str] = {}
    if account_id is not None:
        async with AsyncSessionLocal() as db:
            acc = await _load(db, exchange, account_id, user_id)
        for field in ("api_key", "api_secret", "passphrase", "webhook_url"):
            enc = getattr(acc, field, None)
            if enc:
                current[field] = decrypt(enc)
        if testnet is None:
            testnet = bool(getattr(acc, "testnet", False))
    eff = {**current, **sent}
    refusal, equity = None, None
    if check:
        key, secret = eff.get("api_key", ""), eff.get("api_secret", "")
        if exchange == "bybit":
            refusal = await bybit_key_refusal(key, secret, bool(testnet))
        elif exchange == "cryptorg" and key and secret and ("api_key" in sent or "api_secret" in sent):
            refusal = await bybit_key_refusal(key, secret)   # ключ Bybit счёта Cryptorg — те же правила
        elif exchange == "bitget":
            refusal, equity = await _bitget_refusal(key, secret, eff.get("passphrase", ""))
    if refusal:
        return {"refusal": refusal, "sealed": {}, "tails": {}, "equity": None}
    return {"refusal": None, "equity": equity,
            "sealed": {k: (encrypt(v) if v else None) for k, v in sent.items()},
            # хвосты — только для подсказок «...abcd» у ключа и вебхука; у секрета и пароля — никогда
            "tails": {k: _tail(v) for k, v in eff.items() if k in TAIL_FIELDS}}


async def _bitget_refusal(key: str, secret: str, passphrase: str):
    """(текст отказа или None, equity счёта из проверки)."""
    from app.adapters.bitget_terminal import BitgetTerminalAdapter
    from app.application.key_check import bitget_key_refusal
    probe = BitgetTerminalAdapter(key, secret, passphrase)
    try:
        try:
            check = await asyncio.wait_for(probe.check_key(), 30)
        except asyncio.TimeoutError:
            check = {"ok": False, "error": "Bitget не ответил"}
        if not check["ok"]:
            return f"ключ не работает: {check.get('error')}", None
        # права: без вывода, торговый — с привязкой к IP
        return await bitget_key_refusal(probe), check.get("equity")
    finally:
        await probe.aclose()


async def keys_tails(user_id: int, items: list) -> list:
    """items: [{exchange, account_id, field}] → хвосты (8 символов) или "" — для подсказок «...abcd»."""
    out = []
    async with AsyncSessionLocal() as db:
        for it in items:
            if it.get("field") not in TAIL_FIELDS:
                raise OpError("forbidden", "хвост только ключа или вебхука")
            try:
                acc = await _load(db, it["exchange"], int(it["account_id"]), user_id)
            except OpError:
                out.append("")
                continue
            enc = getattr(acc, it["field"], None)
            out.append(_tail(decrypt(enc)) if enc else "")
    return out


async def bitget_drop(account_id: int) -> None:
    from app.adapters.bitget_executor import drop_bitget_adapter
    await drop_bitget_adapter(account_id)


async def handle(op: str, params: dict) -> Any:
    """Точка входа шлюза: op и параметры из запроса api."""
    if op == "adapter.call":
        return await adapter_call(**params)
    if op == "keys.prepare":
        return await keys_prepare(**params)
    if op == "keys.tails":
        return await keys_tails(**params)
    if op == "bitget.drop":
        return await bitget_drop(**params)
    if op == "stream.hold":
        from app.gateway.streams import holder
        return await holder.hold(**params)
    if op == "ping":
        return "pong"
    raise OpError("forbidden", f"неизвестная операция {op!r}")
