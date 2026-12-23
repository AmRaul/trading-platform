"""
Bitget для терминала: USDT-M фьючерсы (productType USDT-FUTURES) через ccxt.

Как у Bybit в терминале:
- монета-символ BTCUSDT ↔ рынок ccxt BTC/USDT:USDT;
- перед входом счёт переводится в режим хеджа (у Bitget режим — на весь USDT-FUTURES счёт; не вышло,
  например есть открытые позиции, — работаем в том режиме, что стоит, его отдаёт /account/account);
- ордер: рынок или лимит, размер в USDT → количество монет по шагу лота, SL/TP прикрепляются к ордеру;
- закрытие — reduce-only (в хедже ccxt сам ставит tradeSide=close и сторону Bitget);
- SL/TP открытой позиции — place-pos-tpsl; на бирже это план-ордера pos_loss / pos_profit, из них же
  берутся текущие SL/TP позиции (в самой позиции Bitget их не отдаёт).
Все методы возвращают success/ok + error; исключения ccxt наружу не летят.
"""
import asyncio
import logging
import time
from typing import Dict, List, Optional

import ccxt.async_support as ccxt

from app.domain.terminal.orders import OrderRequest, validate_order

logger = logging.getLogger(__name__)

PRODUCT = "USDT-FUTURES"
COIN = "USDT"


def _err(e: Exception) -> str:
    return f"Bitget: {e}"[:300]


def _f(v) -> Optional[float]:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x else None


def _amount(v) -> Optional[float]:
    """Сумма на счёте: 0 — это ноль, а не «нет данных» (в отличие от _f для цен и стопов)."""
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


class BitgetTerminalAdapter:
    capabilities = {"limit": True, "cancel": True, "amend": True, "partial_close": True}

    def __init__(self, api_key: str, api_secret: str, passphrase: str, client=None):
        self._ex = client or ccxt.bitget({
            "apiKey": api_key, "secret": api_secret, "password": passphrase,
            "enableRateLimit": True, "options": {"defaultType": "swap"},
        })
        self._hedged: Optional[bool] = None

    async def aclose(self):
        try:
            await self._ex.close()
        except Exception:
            pass

    # ---------- рынок ----------

    async def _market(self, symbol: str) -> Optional[Dict]:
        """BTCUSDT → рынок USDT-перпа (у Bitget id спота и перпа совпадают — берём swap)."""
        await self._ex.load_markets()
        return next((m for m in self._ex.markets.values()
                     if m.get("id") == symbol and m.get("swap") and m.get("linear") and m.get("settle") == COIN), None)

    async def _ticker(self, symbol: str) -> Optional[Dict]:
        try:
            m = await self._market(symbol)
            return await self._ex.fetch_ticker(m["symbol"]) if m else None
        except Exception as e:
            logger.warning("[Bitget] ticker %s: %s", symbol, e)
            return None

    async def last_price(self, symbol: str) -> Optional[float]:
        t = await self._ticker(symbol)
        return _f(t.get("last")) if t else None

    async def mark_price(self, symbol: str) -> Optional[float]:
        t = await self._ticker(symbol)
        if not t:
            return None
        return _f((t.get("info") or {}).get("markPrice")) or _f(t.get("last"))

    # ---------- счёт ----------

    async def wallet_balance(self) -> Dict:
        try:
            resp = await self._ex.private_mix_get_v2_mix_account_accounts({"productType": PRODUCT})
        except Exception as e:
            return {"ok": False, "error": _err(e)}
        acc = next((a for a in resp.get("data") or [] if a.get("marginCoin") == COIN), None)
        if not acc:
            return {"ok": False, "error": "Bitget: нет USDT-счёта фьючерсов"}
        return {"ok": True, "account_type": PRODUCT,
                "equity": _amount(acc.get("accountEquity") or acc.get("usdtEquity")),
                "wallet": _amount(acc.get("available")),
                "available": _amount(acc.get("crossedMaxAvailable") or acc.get("available")),
                "unrealized_pnl": _amount(acc.get("unrealizedPL")) or 0.0, "margin": _amount(acc.get("locked"))}

    async def _plan_tpsl(self) -> List[Dict]:
        """Активные SL/TP позиций и частичные TP/SL (план-ордера profit_loss)."""
        resp = await self._ex.private_mix_get_v2_mix_order_orders_plan_pending(
            {"productType": PRODUCT, "planType": "profit_loss"})
        data = resp.get("data") or {}
        return (data.get("entrustedList") if isinstance(data, dict) else data) or []

    async def open_positions(self) -> Dict:
        try:
            resp, plans = await asyncio.gather(
                self._ex.private_mix_get_v2_mix_position_all_position({"productType": PRODUCT, "marginCoin": COIN}),
                self._plan_tpsl())
        except Exception as e:
            return {"ok": False, "error": _err(e)}
        stops: Dict[tuple, Dict[str, float]] = {}
        for p in plans:
            side = (p.get("posSide") or p.get("holdSide") or "").upper()
            kind = {"pos_loss": "stop_loss", "pos_profit": "take_profit"}.get(p.get("planType"))
            if kind and side in ("LONG", "SHORT"):
                stops.setdefault((p.get("symbol"), side), {})[kind] = _f(p.get("triggerPrice"))
        rows = []
        for r in resp.get("data") or []:
            size = _f(r.get("total"))
            if not size:
                continue
            side = (r.get("holdSide") or "").upper()
            mark, avg = _f(r.get("markPrice")) or 0.0, _f(r.get("openPriceAvg")) or 0.0
            st = stops.get((r.get("symbol"), side), {})
            rows.append({
                "symbol": r.get("symbol"), "side": side, "size": size, "avg_price": avg, "mark_price": mark,
                "value_usdt": round(size * mark, 2), "unrealized_pnl": _f(r.get("unrealizedPL")) or 0.0,
                "leverage": r.get("leverage"), "liq_price": _f(r.get("liquidationPrice")),
                "stop_loss": st.get("stop_loss"), "take_profit": st.get("take_profit"),
                "opened_at_ms": int(r.get("cTime") or 0) or None,
            })
        return {"ok": True, "positions": rows}

    async def open_orders(self, symbol: Optional[str] = None) -> Dict:
        try:
            resp, plans = await asyncio.gather(
                self._ex.private_mix_get_v2_mix_order_orders_pending(
                    {"productType": PRODUCT, **({"symbol": symbol} if symbol else {})}),
                self._plan_tpsl())
        except Exception as e:
            return {"ok": False, "error": _err(e)}
        data = resp.get("data") or {}
        rows = (data.get("entrustedList") if isinstance(data, dict) else data) or []
        out = []
        for r in rows:
            pos_side = (r.get("posSide") or "").upper()
            buy = r.get("side") == "buy"
            close = r.get("tradeSide") == "close" or r.get("reduceOnly") == "YES"
            if pos_side not in ("LONG", "SHORT"):  # односторонний режим
                pos_side = ("SHORT" if buy else "LONG") if close else ("LONG" if buy else "SHORT")
            out.append({
                "order_id": r.get("orderId"), "client_id": r.get("clientOid") or None, "symbol": r.get("symbol"),
                # в хедже Bitget закрывающий ордер лонга — side=buy; показываем реальное направление сделки
                "side": ("Sell" if pos_side == "LONG" else "Buy") if close else ("Buy" if pos_side == "LONG" else "Sell"),
                "position_side": pos_side, "type": r.get("orderType"), "price": _f(r.get("price")),
                "qty": _f(r.get("size")), "filled_qty": _f(r.get("baseVolume")), "trigger_price": None,
                "reduce_only": close, "kind": None, "stop_loss": _f(r.get("presetStopLossPrice")),
                "take_profit": _f(r.get("presetStopSurplusPrice")), "status": r.get("status"),
                "created_ms": int(r.get("cTime") or 0) or None,
            })
        for p in plans:
            if symbol and p.get("symbol") != symbol:
                continue
            kind = {"pos_loss": "StopLoss", "pos_profit": "TakeProfit", "loss_plan": "PartialStopLoss",
                    "profit_plan": "PartialTakeProfit", "moving_plan": "TrailingStop"}.get(p.get("planType"), "Stop")
            side = (p.get("posSide") or p.get("holdSide") or "").upper()
            out.append({
                "order_id": p.get("orderId"), "client_id": None, "symbol": p.get("symbol"),
                "side": "Sell" if side == "LONG" else "Buy", "position_side": side or "LONG", "type": "market",
                "price": None, "qty": _f(p.get("size")), "filled_qty": None, "trigger_price": _f(p.get("triggerPrice")),
                "reduce_only": True, "kind": kind, "stop_loss": None, "take_profit": None,
                "status": p.get("planStatus"), "created_ms": int(p.get("cTime") or 0) or None,
            })
        return {"ok": True, "orders": out}

    # ---------- режим, плечо ----------

    async def _ensure_hedge(self, symbol: str) -> bool:
        """Перевести счёт в хедж; не вышло — узнать режим, что стоит. Возвращает hedged."""
        if self._hedged is not None:
            return self._hedged
        try:
            await self._ex.set_position_mode(True, None, {"productType": PRODUCT})
            self._hedged = True
            return True
        except Exception as e:
            logger.info("[Bitget] хедж не включён (%s) — читаю режим счёта", e)
        try:
            resp = await self._ex.private_mix_get_v2_mix_account_account(
                {"symbol": symbol, "productType": PRODUCT, "marginCoin": COIN})
            self._hedged = (resp.get("data") or {}).get("posMode") == "hedge_mode"
        except Exception as e:
            logger.warning("[Bitget] режим счёта не прочитан: %s — считаю односторонним", e)
            self._hedged = False
        return self._hedged

    async def _set_leverage(self, market: Dict, leverage: int) -> Optional[str]:
        try:
            await self._ex.set_leverage(int(leverage), market["symbol"], {"marginCoin": COIN, "marginMode": "cross"})
            return None
        except Exception as e:
            msg = str(e)
            if "same" in msg.lower() or "not modified" in msg.lower():
                return None
            return f"Bitget: не удалось выставить плечо {leverage}x: {msg}"[:300]

    # ---------- ордера ----------

    def _amount(self, market: Dict, usdt: float, price: float) -> tuple:
        raw = usdt / price
        try:
            amount = float(self._ex.amount_to_precision(market["symbol"], raw))
        except Exception:
            amount = 0.0
        min_amt = ((market.get("limits") or {}).get("amount") or {}).get("min") or 0
        if amount <= 0 or (min_amt and amount < min_amt):
            return None, f"{usdt:.2f} USDT меньше минимального лота {market['id']}: {min_amt} ≈ {min_amt * price:.2f} USDT"
        return amount, ""

    async def place(self, req: OrderRequest) -> Dict:
        try:
            market = await self._market(req.symbol)
        except Exception as e:
            return {"success": False, "error": _err(e)}
        if not market:
            return {"success": False, "error": f"на Bitget нет USDT-перпа {req.symbol}"}
        last = await self.last_price(req.symbol)
        if not last:
            return {"success": False, "error": f"нет цены {req.symbol} на Bitget"}
        errors = validate_order(req, last)
        if errors:
            return {"success": False, "error": "; ".join(errors)}
        price = req.price if req.order_type == "limit" else last
        amount, err = self._amount(market, req.amount_usdt, price)
        if amount is None:
            return {"success": False, "error": err}
        hedged = await self._ensure_hedge(req.symbol)
        lev_err = await self._set_leverage(market, req.leverage)
        if lev_err:
            return {"success": False, "error": lev_err}
        params: Dict = {"hedged": hedged, "marginMode": "cross"}
        if req.client_id:
            params["clientOrderId"] = req.client_id[:32]
        if req.stop_loss:
            params["stopLoss"] = {"triggerPrice": req.stop_loss}
        if req.take_profit:
            params["takeProfit"] = {"triggerPrice": req.take_profit}
        try:
            order = await self._ex.create_order(market["symbol"], req.order_type, "buy" if req.side == "LONG" else "sell",
                                                amount, req.price if req.order_type == "limit" else None, params)
        except Exception as e:
            return {"success": False, "error": _err(e)}
        return {"success": True, "order_id": order.get("id"), "qty": amount, "price": req.price or last}

    async def cancel(self, symbol: str, order_id: str) -> Dict:
        try:
            market = await self._market(symbol)
            await self._ex.cancel_order(order_id, market["symbol"])
        except Exception as e:
            return {"success": False, "error": _err(e)}
        return {"success": True}

    async def amend_price(self, symbol: str, order_id: str, price: float) -> Dict:
        if not price or price <= 0:
            return {"success": False, "error": "цена должна быть больше нуля"}
        try:
            market = await self._market(symbol)
            order = await self._ex.fetch_order(order_id, market["symbol"])
            remaining = order.get("remaining") or order.get("amount")
            await self._ex.edit_order(order_id, market["symbol"], "limit", order.get("side"), remaining, price,
                                      {"newClientOid": f"amend{int(time.time() * 1000)}"})
        except Exception as e:
            return {"success": False, "error": _err(e)}
        return {"success": True, "price": price}

    async def set_stops(self, symbol: str, side: str, stop_loss: Optional[float],
                        take_profit: Optional[float]) -> Dict:
        """SL/TP позиции: None — не менять, 0 — снять (отмена план-ордера pos_loss / pos_profit этой стороны).
        holdSide: в хедже long/short, в одностороннем режиме buy/sell."""
        hold = side.lower() if self._hedged is not False else {"long": "buy", "short": "sell"}[side.lower()]
        try:
            market = await self._market(symbol)
            for value, plan in ((stop_loss, "pos_loss"), (take_profit, "pos_profit")):
                if value == 0:
                    for p in await self._plan_tpsl():
                        if (p.get("symbol") == symbol and p.get("planType") == plan
                                and (p.get("posSide") or p.get("holdSide")) in (hold, side.lower())):
                            await self._ex.private_mix_post_v2_mix_order_cancel_plan_order({
                                "symbol": symbol, "productType": PRODUCT, "marginCoin": COIN,
                                "orderIdList": [{"orderId": p.get("orderId")}], "planType": plan})
            req: Dict = {"symbol": symbol, "productType": PRODUCT, "marginCoin": COIN, "holdSide": hold}
            if stop_loss:
                req["stopLossTriggerPrice"] = self._ex.price_to_precision(market["symbol"], stop_loss)
                req["stopLossTriggerType"] = "mark_price"
            if take_profit:
                req["stopSurplusTriggerPrice"] = self._ex.price_to_precision(market["symbol"], take_profit)
                req["stopSurplusTriggerType"] = "mark_price"
            if len(req) > 4:
                await self._ex.private_mix_post_v2_mix_order_place_pos_tpsl(req)
        except Exception as e:
            return {"success": False, "error": _err(e)}
        return {"success": True}

    async def close(self, symbol: str, side: str, fraction: float = 1.0, price: Optional[float] = None) -> Dict:
        if not 0 < fraction <= 1:
            return {"success": False, "error": "доля закрытия от 0 до 1"}
        pos = await self.open_positions()
        if not pos.get("ok"):
            return {"success": False, "error": pos.get("error")}
        p = next((x for x in pos["positions"] if x["symbol"] == symbol and x["side"] == side), None)
        if not p:
            return {"success": False, "error": f"нет открытой позиции {symbol} {side}"}
        try:
            market = await self._market(symbol)
            amount = float(self._ex.amount_to_precision(market["symbol"], p["size"] * fraction))
            if amount <= 0:
                return {"success": False, "error": "доля меньше минимального лота"}
            if price is not None:
                last = await self.last_price(symbol)
                if last and abs(price - last) / last > 0.5:
                    return {"success": False, "error": f"цена {price} дальше 50% от рынка ({last}) — проверьте цену"}
            hedged = await self._ensure_hedge(symbol)
            order = await self._ex.create_order(
                market["symbol"], "limit" if price else "market", "sell" if side == "LONG" else "buy", amount, price,
                {"reduceOnly": True, "hedged": hedged, "marginMode": "cross"})
        except Exception as e:
            return {"success": False, "error": _err(e)}
        return {"success": True, "qty": amount, "order_id": order.get("id"), "price": price}

    # ---------- история ----------

    async def account_overview(self, days: int = 7, now_ms: Optional[int] = None) -> Dict:
        """Закрытые позиции за days дней (history-position), как closed у Bybit."""
        now_ms = now_ms or int(time.time() * 1000)
        start = now_ms - days * 86_400_000
        closed, end_id = [], None
        try:
            for _ in range(20):
                req = {"productType": PRODUCT, "startTime": str(start), "endTime": str(now_ms), "limit": "100"}
                if end_id:
                    req["idLessThan"] = end_id
                resp = await self._ex.private_mix_get_v2_mix_position_history_position(req)
                data = resp.get("data") or {}
                rows = data.get("list") or []
                for r in rows:
                    qty = _f(r.get("closeTotalPos")) or _f(r.get("openTotalPos")) or 0.0
                    entry = _f(r.get("openAvgPrice")) or 0.0
                    closed.append({
                        "symbol": r.get("symbol"), "side": (r.get("holdSide") or "").upper(), "qty": qty,
                        "entry_price": entry, "exit_price": _f(r.get("closeAvgPrice")) or 0.0,
                        "value_usdt": round(qty * entry, 2), "pnl": _f(r.get("netProfit")) or _f(r.get("pnl")) or 0.0,
                        "leverage": None, "closed_at_ms": int(r.get("utime") or r.get("ctime") or 0),
                    })
                end_id = data.get("endId")
                if not rows or not end_id or len(rows) < 100:
                    break
        except Exception as e:
            return {"ok": False, "error": _err(e)}
        closed.sort(key=lambda c: -c["closed_at_ms"])
        return {"ok": True, "positions": [], "closed": closed, "days": days}

    async def fills(self, symbol: str, days: int = 30, now_ms: Optional[int] = None) -> Dict:
        """Исполнения по монете за days дней (fill-history, окнами по 7 дней), как fills у Bybit."""
        now_ms = now_ms or int(time.time() * 1000)
        week = 7 * 86_400_000
        start_limit = now_ms - days * 86_400_000
        out, end = [], now_ms
        try:
            while end > start_limit:
                start = max(start_limit, end - week)
                end_id = None
                for _ in range(10):
                    req = {"productType": PRODUCT, "symbol": symbol, "startTime": str(start), "endTime": str(end),
                           "limit": "100"}
                    if end_id:
                        req["idLessThan"] = end_id
                    data = (await self._ex.private_mix_get_v2_mix_order_fill_history(req)).get("data") or {}
                    rows = data.get("fillList") or []
                    for r in rows:
                        ts = (r.get("tradeSide") or "").lower()
                        # хедж: open / close; односторонний режим: buy_single / sell_single — не знаем
                        action = "close" if "close" in ts else "open" if ts == "open" else None
                        out.append({"time_ms": int(r.get("cTime") or 0), "price": _f(r.get("price")) or 0.0,
                                    "qty": _amount(r.get("baseVolume")) or 0.0, "side": (r.get("side") or "").lower(),
                                    "action": action})
                    end_id = data.get("endId")
                    if not rows or not end_id or len(rows) < 100:
                        break
                end = start
        except Exception as e:
            return {"ok": False, "error": _err(e)}
        out.sort(key=lambda f: f["time_ms"])
        return {"ok": True, "fills": out}

    async def key_info(self) -> Dict:
        """Права и IP ключа: классический счёт — /api/v2/spot/account/info, единый (UTA) — /api/v3/account/info.
        {"ok", "info"} — data ответа, или {"ok": False, "error"}."""
        errors = []
        for call in (self._ex.private_spot_get_v2_spot_account_info, self._ex.private_uta_get_v3_account_info):
            try:
                data = (await call()).get("data")
            except Exception as e:
                errors.append(_err(e))
                continue
            if isinstance(data, dict):
                return {"ok": True, "info": data}
        return {"ok": False, "error": "; ".join(errors) or "Bitget не отдал права ключа"}

    async def check_key(self) -> Dict:
        bal = await self.wallet_balance()
        return {"ok": bal["ok"], "error": bal.get("error"), "equity": bal.get("equity")}


# ---------- публичные свечи (для графика терминала) ----------

TF_CCXT = {"1": "1m", "3": "3m", "5": "5m", "15": "15m", "30": "30m", "60": "1h", "120": "2h", "240": "4h", "D": "1d"}
_public: Optional["ccxt.bitget"] = None


def _public_client():
    global _public
    if _public is None:
        _public = ccxt.bitget({"enableRateLimit": True, "options": {"defaultType": "swap"}})
    return _public


async def bitget_klines(symbol: str, timeframe: str, start_ms: int, end_ms: int, client=None) -> List[Dict]:
    """Свечи USDT-перпа Bitget [start, end] в формате BybitMarketDataAdapter.get_klines_range
    (timestamp ms, open, high, low, close, volume), по возрастанию времени. Нет монеты — пустой список."""
    ex = client or _public_client()
    tf = TF_CCXT[timeframe]
    await ex.load_markets()
    market = next((m for m in ex.markets.values()
                   if m.get("id") == symbol and m.get("swap") and m.get("linear") and m.get("settle") == COIN), None)
    if not market:
        return []
    iv = ex.parse_timeframe(tf) * 1000
    out: Dict[int, Dict] = {}
    since = start_ms
    for _ in range(60):  # запросы по 200 свечей: 3000 + прогрев 1000 и пустые окна до листинга
        try:
            rows = await ex.fetch_ohlcv(market["symbol"], tf, since, 200)
        except Exception as e:
            logger.warning("[Bitget] свечи %s %s: %s", symbol, tf, e)
            break
        rows = [r for r in rows if r[0] >= since and r[0] <= end_ms]
        if not rows:
            if out or since + 200 * iv > end_ms:
                break
            since += 199 * iv  # окно до листинга пустое — дальше, с перекрытием в свечу (граница не отдаётся)
            continue
        for t, o, h, lo, c, v in rows:
            out[int(t)] = {"timestamp": int(t), "open": float(o), "high": float(h), "low": float(lo),
                           "close": float(c), "volume": float(v or 0)}
        last = rows[-1][0]
        if last + iv > end_ms or last <= since:
            break
        since = last  # Bitget не отдаёт свечу ровно на startTime — начинаем с последней полученной (дубль схлопнется)
    return [out[t] for t in sorted(out)]
