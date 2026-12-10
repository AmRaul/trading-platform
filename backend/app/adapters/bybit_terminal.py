"""
Bybit для терминала: ручные ордера без бота на USDT-перпах (category=linear).

Наследует BybitExecutorAdapter ради общего: режим хеджа на монете и positionIdx по нему,
округление количества до шага лота и цены до тика, плечо монеты. Ручная позиция и позиция
бота по одной монете и стороне на одном аккаунте — это одна позиция на бирже; роут терминала
не даёт трогать позиции, которые ведёт бот.
"""
import logging
from decimal import Decimal, ROUND_DOWN
from typing import Dict, Optional

from app.adapters.bybit_executor import BybitExecutorAdapter
from app.domain.terminal.orders import OrderRequest, validate_order

logger = logging.getLogger(__name__)


def _err(e: Exception) -> str:
    return str(e)[:300]


class BybitTerminalAdapter(BybitExecutorAdapter):

    async def _ticker(self, symbol: str) -> Optional[Dict]:
        try:
            resp = await self._run(lambda: self._client.get_tickers(category="linear", symbol=symbol))
        except Exception as e:
            logger.warning(f"[Bybit terminal] get_tickers {symbol}: {e}")
            return None
        rows = resp.get("result", {}).get("list", []) if resp.get("retCode") == 0 else []
        return rows[0] if rows else None

    async def last_price(self, symbol: str) -> Optional[float]:
        t = await self._ticker(symbol)
        return float(t["lastPrice"]) if t and t.get("lastPrice") else None

    async def mark_price(self, symbol: str) -> Optional[float]:
        t = await self._ticker(symbol)
        return float(t["markPrice"]) if t and t.get("markPrice") else None

    @staticmethod
    def _order_row(r: Dict) -> Dict:
        idx = int(r.get("positionIdx") or 0)
        buy = r.get("side") == "Buy"
        reduce_only = bool(r.get("reduceOnly"))
        if idx in (1, 2):
            pos_side = "LONG" if idx == 1 else "SHORT"
        else:  # односторонний режим: закрывающий ордер — против позиции
            pos_side = ("SHORT" if buy else "LONG") if reduce_only else ("LONG" if buy else "SHORT")
        num = lambda k: float(r.get(k) or 0) or None  # noqa: E731
        return {
            "order_id": r.get("orderId"), "client_id": r.get("orderLinkId") or None,
            "symbol": r.get("symbol"), "side": "Buy" if buy else "Sell", "position_side": pos_side,
            "type": (r.get("orderType") or "").lower(), "price": num("price"), "qty": num("qty"),
            "filled_qty": num("cumExecQty"), "trigger_price": num("triggerPrice"),
            "reduce_only": reduce_only, "kind": r.get("stopOrderType") or None,
            "stop_loss": num("stopLoss"), "take_profit": num("takeProfit"),
            "status": r.get("orderStatus"), "created_ms": int(r.get("createdTime") or 0) or None,
        }

    async def open_orders(self, symbol: Optional[str] = None) -> Dict:
        """Активные ордера: лимитные, условные и SL/TP позиций (kind = StopLoss/TakeProfit)."""
        kw = {"category": "linear", "limit": 50}
        if symbol:
            kw["symbol"] = symbol
        else:
            kw["settleCoin"] = "USDT"
        rows, cursor = [], None
        try:
            for _ in range(10):
                if cursor:
                    kw["cursor"] = cursor
                resp = await self._run(lambda kw=dict(kw): self._client.get_open_orders(**kw))
                if resp.get("retCode") != 0:
                    return {"ok": False, "error": resp.get("retMsg")}
                result = resp.get("result", {})
                rows += result.get("list", [])
                cursor = result.get("nextPageCursor")
                if not cursor:
                    break
        except Exception as e:
            return {"ok": False, "error": _err(e)}
        return {"ok": True, "orders": [self._order_row(r) for r in rows]}

    async def place(self, req: OrderRequest) -> Dict:
        last = await self.last_price(req.symbol)
        if not last:
            return {"success": False, "error": f"нет цены {req.symbol} на Bybit — монета не торгуется?"}
        errors = validate_order(req, last)
        if errors:
            return {"success": False, "error": "; ".join(errors)}
        price = req.price if req.order_type == "limit" else last
        try:
            qty, err = await self._qty_for_usdt(req.symbol, req.amount_usdt, price)
            if qty is None:
                return {"success": False, "error": err}
            await self._prepare_entry_mode(req.symbol)
            lev_err = await self._ensure_leverage(req.symbol, req.leverage)
            if lev_err:
                return {"success": False, "error": lev_err}
            kw = {"side": self._side(req.side), "orderType": "Market" if req.order_type == "market" else "Limit",
                  "qty": qty}
            if req.order_type == "limit":
                kw["price"] = await self._price_str(req.symbol, req.price)
                kw["timeInForce"] = "GTC"
            if req.client_id:
                kw["orderLinkId"] = req.client_id[:36]
            if req.stop_loss or req.take_profit:
                kw["tpslMode"] = "Full"
                if req.stop_loss:
                    kw["stopLoss"] = await self._price_str(req.symbol, req.stop_loss)
                if req.take_profit:
                    kw["takeProfit"] = await self._price_str(req.symbol, req.take_profit)
            resp = await self._place_order(req.symbol, req.side, **kw)
        except Exception as e:
            return {"success": False, "error": _err(e)}
        if resp.get("retCode") != 0:
            return {"success": False, "error": resp.get("retMsg")}
        return {"success": True, "order_id": resp.get("result", {}).get("orderId"), "qty": qty,
                "price": kw.get("price") or last}

    async def cancel(self, symbol: str, order_id: str) -> Dict:
        try:
            resp = await self._run(lambda: self._client.cancel_order(category="linear", symbol=symbol,
                                                                     orderId=order_id))
        except Exception as e:
            return {"success": False, "error": _err(e)}
        if resp.get("retCode") != 0:
            return {"success": False, "error": resp.get("retMsg")}
        return {"success": True}

    async def amend_price(self, symbol: str, order_id: str, price: float) -> Dict:
        if not price or price <= 0:
            return {"success": False, "error": "цена должна быть больше нуля"}
        try:
            p = await self._price_str(symbol, price)
            resp = await self._run(lambda: self._client.amend_order(category="linear", symbol=symbol,
                                                                    orderId=order_id, price=p))
        except Exception as e:
            return {"success": False, "error": _err(e)}
        if resp.get("retCode") != 0:
            return {"success": False, "error": resp.get("retMsg")}
        return {"success": True, "price": p}

    async def set_stops(self, symbol: str, side: str, stop_loss: Optional[float],
                        take_profit: Optional[float]) -> Dict:
        """SL/TP позиции по цене: None — не менять, 0 — снять."""
        params: Dict = {"category": "linear", "symbol": symbol, "tpslMode": "Full"}
        try:
            params["positionIdx"] = await self._idx(symbol, side)
            if stop_loss is not None:
                params["stopLoss"] = "0" if stop_loss == 0 else await self._price_str(symbol, stop_loss)
            if take_profit is not None:
                params["takeProfit"] = "0" if take_profit == 0 else await self._price_str(symbol, take_profit)
            if "stopLoss" not in params and "takeProfit" not in params:
                return {"success": True}
            resp = await self._run(lambda: self._client.set_trading_stop(**params))
        except Exception as e:
            return {"success": False, "error": _err(e)}
        if resp.get("retCode") != 0:
            return {"success": False, "error": resp.get("retMsg")}
        return {"success": True}

    async def close(self, symbol: str, side: str, fraction: float = 1.0, price: Optional[float] = None) -> Dict:
        """Закрыть долю позиции (reduce-only): по рынку или лимитом по price. fraction 1 — целиком.
        Лимит на закрытие только уменьшает позицию: если позицию закроют раньше, ордер биржа отменит."""
        if not 0 < fraction <= 1:
            return {"success": False, "error": "доля закрытия от 0 до 1"}
        if price is not None:
            if price <= 0:
                return {"success": False, "error": "цена должна быть больше нуля"}
            last = await self.last_price(symbol)
            if last and abs(price - last) / last > 0.5:
                return {"success": False, "error": f"цена {price} дальше 50% от рынка ({last}) — проверьте цену"}
        pos = await self.get_position(symbol, side)
        if pos is None:
            return {"success": False, "error": "Bybit не отдал позицию — закрытие не отправлено"}
        size = pos[0]
        if size <= 0:
            return {"success": False, "error": f"нет открытой позиции {symbol} {side}"}
        try:
            if fraction < 1:
                inst = await self._instrument(symbol)
                if not inst:
                    return {"success": False, "error": f"нет параметров лота {symbol}"}
                step, min_qty, _ = inst
                q = (Decimal(str(size)) * Decimal(str(fraction)) / step).to_integral_value(ROUND_DOWN) * step
                if q < min_qty:
                    return {"success": False, "error": f"доля меньше минимального лота {min_qty}"}
                qty = format(q.normalize(), "f")
            else:
                qty = format(Decimal(str(size)).normalize(), "f")
            kw = {"side": self._opposite_side(side), "qty": qty, "reduceOnly": True}
            if price is None:
                kw["orderType"] = "Market"
            else:
                kw.update(orderType="Limit", price=await self._price_str(symbol, price), timeInForce="GTC")
            resp = await self._place_order(symbol, side, **kw)
        except Exception as e:
            return {"success": False, "error": _err(e)}
        if resp.get("retCode") != 0:
            return {"success": False, "error": resp.get("retMsg")}
        return {"success": True, "qty": qty, "order_id": resp.get("result", {}).get("orderId"),
                "price": kw.get("price")}
