"""Портфель: балансы и открытые позиции на всех площадках пользователя — только чтение.

Bybit — по ключу аккаунта; Cryptorg — по ключу Bybit «только чтение» его счёта (как /accounts/{id}/exchange);
paper — открытые позиции бумажных ботов из базы, PnL по текущей mark-цене Bybit (без комиссии выхода).
Каждая позиция помечена ботом, который её ведёт (None — не наш бот: вручную или чужой).
Ошибка одной площадки не ломает остальные.
"""
import asyncio
import logging
from typing import Dict, List, Optional, Tuple

import httpx
from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.database import get_db, release
from app.models import Bot, Position, User
from app.models.bybit_account import BybitAccount
from app.models.cryptorg_account import CryptorgAccount

logger = logging.getLogger(__name__)
router = APIRouter()

ACCOUNT_TIMEOUT_SEC = 20


async def _bot_positions(db: AsyncSession, user: User, exchange: str) -> Dict[Tuple[Optional[int], str, str], Dict]:
    """(аккаунт, монета, сторона) → бот и его открытая позиция; аккаунт — bybit_account_id, exchange_account_id (bitget) или account_id."""
    bots = (await db.execute(select(Bot).where(Bot.user_id == user.id, Bot.exchange == exchange))).scalars().all()
    by_id = {b.id: b for b in bots}
    if not by_id:
        return {}
    out = {}
    for p in (await db.execute(select(Position).where(
            Position.bot_id.in_(list(by_id)), Position.is_open == True))).scalars().all():  # noqa: E712
        b = by_id[p.bot_id]
        acc = {"bybit": b.bybit_account_id, "bitget": b.exchange_account_id}.get(exchange, b.account_id)
        out[(acc, p.symbol, p.side)] = {"bot_id": b.id, "name": b.name, "position": p, "bot": b}
    return out


async def _exchange_account(kind: str, account, reader, bots: Dict) -> Dict:
    head = {"kind": kind, "id": account.id, "name": account.name}
    if reader is None:
        return {**head, "ok": False, "error": "нет ключа Bybit «только чтение» — счёт не виден", "positions": []}
    # Финансирование и Earn — только у своих счетов Bybit. Cryptorg читается тем же адаптером Bybit
    # (ключ «Bybit-ликвидность» из Cryptorg), но таких разделов у Cryptorg нет.
    other = getattr(reader, "other_wallets", None) if kind == "bybit" else None
    try:
        bal, pos, *rest = await asyncio.wait_for(
            asyncio.gather(reader.wallet_balance(), reader.open_positions(), *([other()] if other else [])),
            ACCOUNT_TIMEOUT_SEC)
    except asyncio.TimeoutError:
        return {**head, "ok": False, "error": "биржа не ответила", "positions": []}
    if not pos.get("ok"):
        return {**head, "ok": False, "error": pos.get("error"), "positions": []}
    for p in pos["positions"]:
        hit = bots.get((account.id, p["symbol"], p["side"]))
        p["bot"] = {"bot_id": hit["bot_id"], "name": hit["name"]} if hit else None
    return {**head, "ok": True, "error": None,
            "balance": bal if bal.get("ok") else None,
            "balance_error": None if bal.get("ok") else bal.get("error"),
            "positions": pos["positions"],
            **({"other_wallets": rest[0]} if rest else {})}


STABLES = {"USDT", "USDC", "USDE", "DAI", "FDUSD", "USD1", "PYUSD"}
WALLET_TITLE = {"funding": "Финансирование", "earn": "Earn"}


async def _spot_prices() -> Dict[str, float]:
    """Цены спота Bybit в USDT — оценить монеты финансирования и Earn. Один публичный запрос."""
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get("https://api.bybit.com/v5/market/tickers", params={"category": "spot"})
            r.raise_for_status()
            return {t["symbol"]: float(t["lastPrice"]) for t in r.json()["result"]["list"] if t.get("lastPrice")}
    except Exception as e:
        logger.warning("portfolio: цены спота Bybit недоступны: %s", e)
        return {}


def coin_usd(coin: str, amount: float, prices: Dict[str, float]) -> Optional[float]:
    if coin in STABLES:
        return amount
    p = prices.get(f"{coin}USDT") or prices.get(f"{coin}USDC")
    return amount * p if p else None


def value_wallets(other: Dict, prices: Dict[str, float]) -> Dict:
    """Монеты финансирования и Earn → $; монета без цены в сумму не входит (помечена usd=None)."""
    out = {}
    for key, w in other.items():
        coins = [{**c, "usd": None if (u := coin_usd(c["coin"], c["amount"], prices)) is None else round(u, 2)}
                 for c in w.get("coins", [])]
        coins.sort(key=lambda c: c["usd"] or 0, reverse=True)
        out[key] = {"title": WALLET_TITLE.get(key, key), "ok": w.get("ok", False), "error": w.get("error"),
                    "coins": coins, "usd_total": round(sum(c["usd"] or 0 for c in coins), 2)}
    return out


async def _mark_prices(symbols: List[str]) -> Dict[str, float]:
    if not symbols:
        return {}
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get("https://api.bybit.com/v5/market/tickers", params={"category": "linear"})
            r.raise_for_status()
            return {t["symbol"]: float(t["markPrice"]) for t in r.json()["result"]["list"] if t["symbol"] in symbols}
    except Exception as e:
        logger.warning("portfolio: mark-цены Bybit недоступны: %s", e)
        return {}


def paper_rows(bots: Dict, marks: Dict[str, float]) -> List[Dict]:
    rows = []
    for (_, symbol, side), hit in bots.items():
        p = hit["position"]
        # total_size у бота — объём позиции в USDT по средней цене, не количество монет
        notional, avg = float(p.total_size or 0), float(p.average_price or 0)
        if notional <= 0 or avg <= 0:
            continue
        qty = notional / avg
        mark = marks.get(symbol)
        upl = None if mark is None else round(qty * (mark - avg) * (1 if side == "LONG" else -1), 2)
        rows.append({"symbol": symbol, "side": side, "size": qty, "avg_price": avg, "mark_price": mark,
                     "value_usdt": round(qty * (mark or avg), 2), "unrealized_pnl": upl,
                     "stop_loss": p.trailing_sl or p.current_sl, "leverage": None,
                     "forward_test": hit["bot"].forward_test,
                     "bot": {"bot_id": hit["bot_id"], "name": hit["name"]}})
    return sorted(rows, key=lambda r: (r["symbol"], r["side"]))


@router.get("/exchanges")
async def exchanges(db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    from app.gateway.client import RemoteAdapter

    def reader(kind, a):
        """Чтение счёта через шлюз бирж (ключи — только там); Cryptorg без ключа чтения — None."""
        if kind == "cryptorg" and not (a.api_key and a.api_secret):
            return None
        return RemoteAdapter("reader", kind, a.id, a.user_id, timeout=ACCOUNT_TIMEOUT_SEC + 5)

    bybit_accs = (await db.execute(select(BybitAccount).where(BybitAccount.user_id == current_user.id)
                                   .order_by(BybitAccount.id))).scalars().all()
    cryptorg_accs = (await db.execute(select(CryptorgAccount).where(CryptorgAccount.user_id == current_user.id)
                                      .order_by(CryptorgAccount.id))).scalars().all()
    bybit_bots = await _bot_positions(db, current_user, "bybit")
    cryptorg_bots = await _bot_positions(db, current_user, "cryptorg")
    paper_bots = await _bot_positions(db, current_user, "paper")

    jobs = [_exchange_account("bybit", a, reader("bybit", a), bybit_bots) for a in bybit_accs]
    jobs += [_exchange_account("cryptorg", a, reader("cryptorg", a), cryptorg_bots) for a in cryptorg_accs]
    from app.models.exchange_account import ExchangeAccount
    bitget_accs = (await db.execute(select(ExchangeAccount).where(
        ExchangeAccount.user_id == current_user.id, ExchangeAccount.exchange == "bitget")
        .order_by(ExchangeAccount.id))).scalars().all()
    bitget_bots = await _bot_positions(db, current_user, "bitget") if bitget_accs else {}
    jobs += [_exchange_account("bitget", a, reader("bitget", a), bitget_bots) for a in bitget_accs]
    await release(db)   # дальше ждём биржи — соединение базы не держим
    accounts, marks, spot = await asyncio.gather(
        asyncio.gather(*jobs),
        _mark_prices(sorted({s for (_, s, _) in paper_bots})),
        _spot_prices() if bybit_accs else asyncio.sleep(0, result={}))
    for a in accounts:
        if a.get("other_wallets"):
            a["other_wallets"] = value_wallets(a["other_wallets"], spot)
    paper = paper_rows(paper_bots, marks)

    return summarize(list(accounts), paper)


def summarize(accounts: List[Dict], paper: List[Dict]) -> Dict:
    """Итоги по биржам (бумага в капитал не входит) и по бумажным позициям."""
    real = [a for a in accounts if a["ok"]]
    equity = [a["balance"]["equity"] for a in real if a.get("balance") and a["balance"].get("equity") is not None]
    other = sum(w["usd_total"] for a in real for w in (a.get("other_wallets") or {}).values())
    return {
        "accounts": accounts,
        "paper": {"positions": paper,
                  "unrealized_pnl": round(sum(p["unrealized_pnl"] or 0 for p in paper), 2),
                  "value_usdt": round(sum(p["value_usdt"] for p in paper), 2)},
        "summary": {
            "equity_usdt": round(sum(equity), 2),               # торговые счета
            "other_usdt": round(other, 2),                      # финансирование и Earn
            "total_usdt": round(sum(equity) + other, 2),
            "accounts_without_balance": [a["name"] for a in accounts
                                         if not (a["ok"] and a.get("balance") and a["balance"].get("equity") is not None)],
            "open_positions": sum(len(a["positions"]) for a in real),
            "unrealized_pnl": round(sum(p["unrealized_pnl"] for a in real for p in a["positions"]), 2),
        },
    }
