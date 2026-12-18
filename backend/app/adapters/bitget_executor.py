"""
Bitget для ботов: порт ExchangeExecutor поверх терминального адаптера (тот же ccxt-клиент, рынки,
режим счёта, SL/TP позиции план-ордерами pos_loss / pos_profit).

Как у Bybit-исполнителя:
- вход и добор — рыночные ордера на сумму в USDT (количество по шагу лота);
- SL/TP — в % от средней цены позиции с биржи, ставятся после входа и после каждого добора;
- закрытие без количества — вся позиция с биржи; позиции уже нет — успех с already_closed;
- get_open_position_size: размер в монетах, 0 — позиции нет, None — биржу не видно.

Боты работают только в режиме хеджа: в одностороннем режиме у Bitget другие стороны ордеров и SL/TP,
а лонг и шорт двух ботов на одной монете там схлопнулись бы в одну позицию.

Клиенты кэшируются по счёту (bitget_adapter): ccxt держит соединения и справочник рынков,
а build_executor вызывается на каждое действие бота.
"""
import asyncio
import logging
from typing import Dict, Optional

import ccxt.async_support as ccxt

from app.adapters.bitget_terminal import PRODUCT, BitgetTerminalAdapter, _err, _f
from app.core.encryption import decrypt

logger = logging.getLogger(__name__)

AVG_PRICE_TRIES = 6
AVG_PRICE_PAUSE_SEC = 0.5
# Ответа на ордер нет (таймаут, обрыв): ищем его по clientOid, а не отправляем снова
LOOKUP_TRIES = 3
LOOKUP_PAUSE_SEC = 1.0
FINAL_STATES = {"filled", "canceled", "cancelled"}
NO_HEDGE = ("счёт Bitget в одностороннем режиме, а боты работают только в режиме хеджа — "
            "закройте позиции на USDT-M фьючерсах Bitget, бот переключит режим сам")


class BitgetExecutorAdapter(BitgetTerminalAdapter):
    can_verify = True  # биржу видно: неподтверждённое закрытие — не закрывать у себя
    # вход и добор принимают client_id (clientOid), есть find_order — см. application/trading/order_keys.py
    supports_client_id = True

    async def find_order(self, symbol: str, client_id: str) -> Optional[Dict]:
        """Ордер по clientOid: {order_id, filled, qty, avg_price, status, final}, None — такого нет.
        Биржа не ответила — исключение."""
        try:
            resp = await self._ex.private_mix_get_v2_mix_order_detail(
                {"symbol": symbol, "productType": PRODUCT, "clientOid": client_id})
        except ccxt.OrderNotFound:
            return None
        except ccxt.ExchangeError as e:
            if "40109" in str(e) or "not exist" in str(e).lower():
                return None
            raise
        d = (resp or {}).get("data") or {}
        if not d:
            return None
        qty = _f(d.get("baseVolume")) or 0.0
        state = d.get("state") or ""
        return {"order_id": d.get("orderId"), "filled": qty > 0, "qty": qty,
                "avg_price": _f(d.get("priceAvg")), "status": state, "final": state in FINAL_STATES}

    async def _resolve(self, symbol: str, client_id: str, cause: Exception) -> Dict:
        last_err: Optional[Exception] = None
        for _ in range(LOOKUP_TRIES):
            await asyncio.sleep(LOOKUP_PAUSE_SEC)
            try:
                found = await self.find_order(symbol, client_id)
            except Exception as e:
                last_err = e
                continue
            if found and found["filled"]:
                logger.info("[Bitget] %s: ордер %s исполнен (%s @ %s)", symbol, client_id, found["qty"], found["avg_price"])
                return {"success": True, "orderId": found["order_id"], "fill": found}
            if found and found["final"]:
                return {"success": False, "error": f"ордер {client_id} не исполнен: {found['status']}"}
        why = f"поиск ордера не ответил: {last_err}" if last_err else "ордер на бирже не найден"
        return {"success": False, "uncertain": True,
                "error": f"Bitget не ответил на ордер {client_id} ({_err(cause)}); {why} — исход неизвестен"}

    async def _position(self, symbol: str, side: str) -> Optional[Dict]:
        """Позиция стороны: dict, {} — позиции нет, None — биржа не ответила."""
        res = await self.open_positions()
        if not res.get("ok"):
            logger.warning("[Bitget] позиции не прочитаны: %s", res.get("error"))
            return None
        return next((p for p in res["positions"] if p["symbol"] == symbol and p["side"] == side.upper()), {})

    async def _avg_price(self, symbol: str, side: str) -> Optional[float]:
        # позиция у Bitget появляется в ответе API не сразу после рыночного ордера
        for i in range(AVG_PRICE_TRIES):
            p = await self._position(symbol, side)
            if p and p.get("avg_price"):
                return p["avg_price"]
            if i < AVG_PRICE_TRIES - 1:
                await asyncio.sleep(AVG_PRICE_PAUSE_SEC)
        return None

    async def _market_order(self, symbol: str, side: str, amount_usdt: float,
                            leverage: Optional[int] = None, client_id: Optional[str] = None) -> Dict:
        side = side.upper()
        try:
            market = await self._market(symbol)
        except Exception as e:
            return {"success": False, "error": _err(e)}
        if not market:
            return {"success": False, "error": f"на Bitget нет USDT-перпа {symbol}"}
        last = await self.last_price(symbol)
        if not last:
            return {"success": False, "error": f"нет цены {symbol} на Bitget"}
        amount, err = self._amount(market, amount_usdt, last)
        if amount is None:
            return {"success": False, "error": err}
        if not await self._ensure_hedge(symbol):
            self._hedged = None  # перепроверить режим в следующий раз — вдруг позиции уже закрыли
            return {"success": False, "error": NO_HEDGE}
        if leverage:
            lev_err = await self._set_leverage(market, leverage)
            if lev_err:
                return {"success": False, "error": lev_err}
        params = {"hedged": True, "marginMode": "cross", **({"clientOid": client_id} if client_id else {})}
        try:
            order = await self._ex.create_order(market["symbol"], "market", "buy" if side == "LONG" else "sell",
                                                amount, None, params)
        except ccxt.NetworkError as e:
            if not client_id:
                return {"success": False, "error": _err(e)}
            logger.warning("[Bitget] %s: нет ответа на ордер %s (%s) — ищу его на бирже", symbol, client_id, e)
            res = await self._resolve(symbol, client_id, e)
            return {**res, "qty": amount, "price": last} if res["success"] else res
        except Exception as e:
            self._hedged = None
            return {"success": False, "error": _err(e)}
        return {"success": True, "orderId": order.get("id"), "qty": amount, "price": last}

    async def _push_stops(self, symbol: str, side: str, avg: float, sl_percent: Optional[float],
                          tp_percent: Optional[float]) -> Dict:
        long = side.upper() == "LONG"
        sl = (avg * (1 - sl_percent / 100) if long else avg * (1 + sl_percent / 100)) if sl_percent else None
        tp = (avg * (1 + tp_percent / 100) if long else avg * (1 - tp_percent / 100)) if tp_percent else None
        if sl is None and tp is None:
            return {"success": True}
        return await self.set_stops(symbol, side.upper(), sl, tp)

    # ---------- порт ExchangeExecutor ----------

    async def open_position(self, symbol: str, side: str, order_volume_usdt: float, leverage: int,
                            sl_percent: float, tp_percent: float, client_id: Optional[str] = None) -> Dict:
        res = await self._market_order(symbol, side, order_volume_usdt, leverage, client_id=client_id)
        if not res["success"]:
            logger.error("[Bitget] open_position %s %s: %s", symbol, side, res["error"])
            return res
        avg = await self._avg_price(symbol, side)
        if avg:
            st = await self._push_stops(symbol, side, avg, sl_percent, tp_percent)
            if not st["success"]:
                logger.error("[Bitget] SL/TP после входа %s %s: %s", symbol, side, st.get("error"))
        else:
            logger.warning("[Bitget] нет средней цены %s %s после входа — SL/TP не выставлены", symbol, side)
        return {"success": True, "orderId": res["orderId"], "symbol": symbol, "side": side}

    async def add_to_position(self, symbol: str, side: str, amount_usdt: float,
                              client_id: Optional[str] = None) -> Dict:
        res = await self._market_order(symbol, side, amount_usdt, client_id=client_id)
        if not res["success"]:
            logger.error("[Bitget] add_to_position %s %s: %s", symbol, side, res["error"])
            return res
        out = {"success": True, "orderId": res["orderId"], "symbol": symbol, "side": side, "quantity": amount_usdt}
        if (res.get("fill") or {}).get("avg_price"):
            out["fill_price"] = res["fill"]["avg_price"]
        return out

    async def close_position(self, symbol: str, side: str, quantity: Optional[float] = None) -> Dict:
        side = side.upper()
        pos = await self._position(symbol, side)
        if pos is None:
            return {"success": False, "error": "Bitget не отдал позицию — закрытие не отправлено"}
        if not pos:
            return {"success": True, "symbol": symbol, "already_closed": True}
        try:
            market = await self._market(symbol)
            qty = min(float(quantity), pos["size"]) if quantity else pos["size"]
            amount = float(self._ex.amount_to_precision(market["symbol"], qty))
            await self._ex.create_order(market["symbol"], "market", "sell" if side == "LONG" else "buy", amount, None,
                                        {"reduceOnly": True, "hedged": await self._ensure_hedge(symbol),
                                         "marginMode": "cross"})
        except Exception as e:
            logger.error("[Bitget] close_position %s %s: %s", symbol, side, e)
            return {"success": False, "error": _err(e)}
        return {"success": True, "symbol": symbol}

    async def update_stop_and_tp(self, symbol: str, side: str, sl_percent: float,
                                 tp_percent: Optional[float] = None) -> Dict:
        pos = await self._position(symbol, side)
        if not pos or not pos.get("avg_price"):
            return {"success": False, "error": "No open position to update stop/tp for"}
        return await self._push_stops(symbol, side, pos["avg_price"], sl_percent, tp_percent)

    async def get_open_position_size(self, symbol: str, side: str) -> Optional[float]:
        pos = await self._position(symbol, side)
        if pos is None:
            return None
        return pos.get("size") or 0.0


_cache: Dict[tuple, BitgetExecutorAdapter] = {}


def bitget_adapter(account) -> BitgetExecutorAdapter:
    """Адаптер счёта exchange_accounts (и для терминала, и для ботов) — один на счёт и ключ."""
    key = (account.id, account.api_key, account.api_secret, account.passphrase)
    if key not in _cache:
        for old in [k for k in _cache if k[0] == account.id]:  # ключ сменили — старый клиент закрыть
            asyncio.ensure_future(_cache.pop(old).aclose())
        _cache[key] = BitgetExecutorAdapter(decrypt(account.api_key), decrypt(account.api_secret),
                                            decrypt(account.passphrase or ""))
    return _cache[key]


async def drop_bitget_adapter(account_id: int) -> None:
    for k in [k for k in _cache if k[0] == account_id]:
        await _cache.pop(k).aclose()
