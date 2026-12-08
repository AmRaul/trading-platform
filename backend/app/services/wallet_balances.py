"""Балансы EVM-кошелька по сетям — только чтение через публичные RPC, без ключей.

На каждую сеть: нативная монета (eth_getBalance) и стейблкоины USDT/USDC (eth_call balanceOf).
Цена нативных монет — спот Bybit, стейблкоины считаются по 1 USDT. Ошибка одной сети не
ломает остальные: у сети будет error, остальные посчитаются. Результат кэшируется на минуту.
"""
import asyncio
import logging
import os
import re
import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import httpx

logger = logging.getLogger(__name__)

ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")
BALANCE_OF = "0x70a08231"  # balanceOf(address)
CACHE_TTL_SEC = 60
TIMEOUT_SEC = 10.0


@dataclass(frozen=True)
class Token:
    symbol: str
    address: str
    decimals: int


@dataclass(frozen=True)
class Chain:
    key: str
    name: str
    rpc: str
    native: str          # символ нативной монеты
    native_price: str    # спот-пара Bybit для цены нативной монеты
    tokens: Tuple[Token, ...]


def _rpc(key: str, default: str) -> str:
    """RPC можно переопределить переменной окружения, например RPC_ETHEREUM."""
    return os.getenv(f"RPC_{key.upper()}", default)


CHAINS: Tuple[Chain, ...] = (
    Chain("ethereum", "Ethereum", _rpc("ethereum", "https://ethereum-rpc.publicnode.com"), "ETH", "ETHUSDT", (
        Token("USDT", "0xdAC17F958D2ee523a2206206994597C13D831ec7", 6),
        Token("USDC", "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48", 6),
    )),
    Chain("bsc", "BNB Chain", _rpc("bsc", "https://bsc-rpc.publicnode.com"), "BNB", "BNBUSDT", (
        Token("USDT", "0x55d398326f99059fF775485246999027B3197955", 18),
        Token("USDC", "0x8AC76a51cc950d9822D68b83fE1Ad97B32Cd580d", 18),
    )),
    Chain("arbitrum", "Arbitrum", _rpc("arbitrum", "https://arbitrum-one-rpc.publicnode.com"), "ETH", "ETHUSDT", (
        Token("USDT", "0xFd086bC7CD5C481DCC9C85ebE478A1C0b69FCbb9", 6),
        Token("USDC", "0xaf88d065e77c8cC2239327C5EDb3A432268e5831", 6),
    )),
    Chain("base", "Base", _rpc("base", "https://base-rpc.publicnode.com"), "ETH", "ETHUSDT", (
        Token("USDC", "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", 6),
        Token("USDT", "0xfde4C96c8593536E31F229EA8f37b2ADa2699bb2", 6),
    )),
    Chain("polygon", "Polygon", _rpc("polygon", "https://polygon-bor-rpc.publicnode.com"), "POL", "POLUSDT", (
        Token("USDT", "0xc2132D05D31c914a87C6611C10748AEb04B58e8F", 6),
        Token("USDC", "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359", 6),
    )),
)


def normalize_address(address: str) -> str:
    """0x + 40 hex → нижний регистр; иначе ValueError."""
    a = (address or "").strip()
    if not ADDRESS_RE.match(a):
        raise ValueError("адрес кошелька: 0x и 40 шестнадцатеричных символов")
    return a.lower()


def balance_of_data(address: str) -> str:
    return BALANCE_OF + "0" * 24 + address[2:].lower()


def from_units(raw_hex: Optional[str], decimals: int) -> float:
    """Ответ RPC (hex) → количество монет. Пустой ответ ('0x') — ноль."""
    if not raw_hex or raw_hex == "0x":
        return 0.0
    return int(raw_hex, 16) / 10 ** decimals


async def _call(client: httpx.AsyncClient, rpc: str, method: str, params: list) -> str:
    r = await client.post(rpc, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    r.raise_for_status()
    body = r.json()
    if "error" in body:
        raise RuntimeError(body["error"].get("message", str(body["error"])))
    return body["result"]


async def chain_balances(client: httpx.AsyncClient, chain: Chain, address: str) -> Dict:
    """Нативная монета и стейблкоины одной сети. Нулевые балансы не возвращаются."""
    calls = [_call(client, chain.rpc, "eth_getBalance", [address, "latest"])]
    calls += [_call(client, chain.rpc, "eth_call", [{"to": t.address, "data": balance_of_data(address)}, "latest"])
              for t in chain.tokens]
    try:
        raw = await asyncio.gather(*calls)
    except Exception as e:  # сеть недоступна — показываем ошибку только у неё
        logger.warning("wallet balances: %s %s", chain.key, e)
        return {"chain": chain.key, "name": chain.name, "assets": [], "error": "сеть не ответила"}
    assets = [{"symbol": chain.native, "amount": from_units(raw[0], 18), "native": True}]
    assets += [{"symbol": t.symbol, "amount": from_units(x, t.decimals), "native": False}
               for t, x in zip(chain.tokens, raw[1:])]
    return {"chain": chain.key, "name": chain.name, "native_price": chain.native_price,
            "assets": [a for a in assets if a["amount"] > 0], "error": None}


async def native_prices(client: httpx.AsyncClient, pairs: List[str]) -> Dict[str, float]:
    """Спот Bybit; пара без ответа просто не попадает в словарь (стоимость будет None)."""
    out = {}
    try:
        r = await client.get("https://api.bybit.com/v5/market/tickers", params={"category": "spot"})
        r.raise_for_status()
        for t in r.json()["result"]["list"]:
            if t["symbol"] in pairs:
                out[t["symbol"]] = float(t["lastPrice"])
    except Exception as e:
        logger.warning("wallet balances: цены Bybit недоступны: %s", e)
    return out


def price_up(chains: List[Dict], prices: Dict[str, float]) -> Tuple[List[Dict], Optional[float]]:
    """Стоимость в USDT: стейблкоины по 1, нативные — по споту Bybit.
    total=None, если хоть у одного ненулевого актива нет цены (чтобы не показать заниженную сумму)."""
    total, complete = 0.0, True
    for c in chains:
        for a in c["assets"]:
            price = prices.get(c.get("native_price", "")) if a["native"] else 1.0
            a["usdt"] = round(a["amount"] * price, 2) if price is not None else None
            if a["usdt"] is None:
                complete = False
            else:
                total += a["usdt"]
        c["usdt"] = round(sum(a["usdt"] or 0 for a in c["assets"]), 2)
        c.pop("native_price", None)
    return chains, (round(total, 2) if complete else None)


_cache: Dict[str, Tuple[float, Dict]] = {}


async def wallet_balances(address: str, client: Optional[httpx.AsyncClient] = None) -> Dict:
    address = normalize_address(address)
    hit = _cache.get(address)
    if hit and time.monotonic() - hit[0] < CACHE_TTL_SEC:
        return hit[1]
    own = client is None
    client = client or httpx.AsyncClient(timeout=TIMEOUT_SEC)
    try:
        chains = await asyncio.gather(*(chain_balances(client, c, address) for c in CHAINS))
        prices = await native_prices(client, sorted({c.native_price for c in CHAINS}))
    finally:
        if own:
            await client.aclose()
    chains, total = price_up(list(chains), prices)
    result = {"address": address, "chains": chains, "total_usdt": total,
              "errors": [c["name"] for c in chains if c["error"]]}
    if not result["errors"]:  # частичный результат не кэшируем — следующий запрос попробует снова
        _cache[address] = (time.monotonic(), result)
    return result
