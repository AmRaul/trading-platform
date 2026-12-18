import asyncio
import logging
from decimal import Decimal, ROUND_DOWN
from typing import Dict, Optional, Tuple

from pybit.exceptions import InvalidRequestError
from pybit.unified_trading import HTTP

from app.adapters import bybit_clock
from app.core.exchange_pool import run_exchange

logger = logging.getLogger(__name__)

# метки подписанных запросов — по часам Bybit, а не сервера (см. bybit_clock)
bybit_clock.install()

# Ответа на ордер нет (таймаут, обрыв): ищем его по orderLinkId, а не отправляем снова
LOOKUP_TRIES = 3
LOOKUP_PAUSE_SEC = 1.0
# статусы, после которых ордер уже не исполнится
FINAL_STATUSES = {"Filled", "Cancelled", "Rejected", "PartiallyFilledCanceled", "Deactivated"}


def order_view(row: Dict) -> Dict:
    """Строка ордера Bybit → {order_id, filled, qty, avg_price, status, final}."""
    qty = float(row.get("cumExecQty") or 0)
    status = row.get("orderStatus") or ""
    return {"order_id": row.get("orderId"), "filled": qty > 0, "qty": qty,
            "avg_price": float(row.get("avgPrice") or 0) or None, "status": status,
            "final": status in FINAL_STATUSES}


class BybitExecutorAdapter:
    """Adapts pybit's unified_trading HTTP client to the ExchangeExecutor port.

    Unlike Cryptorg (which accepts SL/TP as percent offsets in the same
    webhook that opens the position), Bybit's set_trading_stop needs
    ABSOLUTE prices — and those aren't known until the market order fills.
    So open_position/add_to_position place the order WITHOUT SL/TP, then
    fetch the real avgPrice via get_positions() and push SL/TP as a second
    call. Two API calls instead of one, but SL/TP end up computed from the
    actual fill price, not the pre-slippage entry estimate.

    Режим позиции Bybit задаётся на монету для всего аккаунта, а не на бота. Перед
    входом монета переводится в режим хеджа (positionIdx 1 — LONG, 2 — SHORT): тогда
    лонг одного бота и шорт другого (или обе ноги straddle) по одной монете — разные
    позиции, а не одна общая. Если перевести нельзя (на монете открыта позиция в
    одностороннем режиме), бот работает в том режиме, что стоит на монете.
    Режим монеты узнаётся по get_positions (в хедже строки с positionIdx 1 и 2,
    в одностороннем — 0) и запоминается; hedge — режим, пока узнать не удалось.
    Два бота в ОДНУ сторону по одной монете одного аккаунта всё равно делят позицию.
    """

    # symbol -> (qtyStep, minOrderQty, tickSize); биржевые параметры меняются редко
    _instruments: Dict[str, Tuple[Decimal, Decimal, Decimal]] = {}
    # вход и добор принимают client_id (orderLinkId), есть find_order — см. application/trading/order_keys.py
    supports_client_id = True

    def __init__(self, api_key: str, api_secret: str, testnet: bool = False, hedge: bool = False):
        self._client = HTTP(api_key=api_key, api_secret=api_secret, testnet=testnet)
        self._testnet = testnet
        self._hedge = hedge

    def _modes(self) -> Dict[str, bool]:
        """symbol -> стоит ли на монете режим хеджа (то, что уже узнали с биржи)."""
        if "_mode_cache" not in self.__dict__:
            self._mode_cache: Dict[str, bool] = {}
        return self._mode_cache

    async def _detect_mode(self, symbol: str) -> bool:
        """Режим монеты на аккаунте по строкам позиций. Не узнали — режим по умолчанию (не запоминаем)."""
        try:
            resp = await self._run(lambda: self._client.get_positions(category="linear", symbol=symbol))
            rows = resp.get("result", {}).get("list", []) if resp.get("retCode") == 0 else []
        except Exception as e:  # pybit бросает исключение на retCode != 0
            logger.warning(f"[Bybit] get_positions {symbol} (режим позиции): {e}")
            rows = []
        idxs = {int(r["positionIdx"]) for r in rows if r.get("positionIdx") is not None}
        if not idxs:
            return getattr(self, "_hedge", False)
        hedge = bool(idxs & {1, 2})
        self._modes()[symbol] = hedge
        return hedge

    async def _idx(self, symbol: str, side: str) -> int:
        hedge = self._modes().get(symbol)
        if hedge is None:
            hedge = await self._detect_mode(symbol)
        if not hedge:
            return 0
        return 1 if side.lower() == "long" else 2

    async def ensure_hedge_mode(self, symbol: str) -> Dict:
        """Переключает монету в режим хеджа (нужен до открытия позиций)."""
        try:
            resp = await self._run(lambda: self._client.switch_position_mode(category="linear", symbol=symbol, mode=3))
            code, msg = resp.get("retCode"), resp.get("retMsg")
        except Exception as e:  # pybit бросает исключение на retCode != 0
            code, msg = (110025 if "110025" in str(e) else None), str(e)
        if code in (0, 110025):  # 110025 — режим уже такой
            self._modes()[symbol] = True
            return {"success": True}
        logger.warning(f"[Bybit] switch_position_mode {symbol} failed: {msg}")
        return {"success": False, "error": msg}

    async def _prepare_entry_mode(self, symbol: str) -> None:
        """Перед входом — хедж на монете. Не вышло (на монете открыта позиция в одностороннем
        режиме) — входим в режиме, который стоит на монете, как до перехода на хедж."""
        if (await self.ensure_hedge_mode(symbol))["success"]:
            return
        hedge = await self._detect_mode(symbol)
        logger.warning(f"[Bybit] {symbol}: хедж не включён, вход в режиме {'хеджа' if hedge else 'одностороннем'}")

    async def _place_order(self, symbol: str, pos_side: str, **kw) -> Dict:
        """place_order с positionIdx по режиму монеты. Bybit ответил «positionIdx не совпадает
        с режимом» (режим сменили вручную или другой бот) — перечитать режим и повторить раз."""
        for attempt in range(2):
            idx = await self._idx(symbol, pos_side)
            resp, exc = None, None
            try:
                resp = await self._run(lambda: self._client.place_order(
                    category="linear", symbol=symbol, positionIdx=idx, **kw))
                err = "" if resp.get("retCode") == 0 else str(resp.get("retMsg"))
            except Exception as e:  # pybit бросает исключение на retCode != 0
                exc, err = e, str(e)
            if attempt == 0 and "position idx not match position mode" in err:
                logger.warning(f"[Bybit] {symbol}: positionIdx {idx} не подходит к режиму монеты — перечитываю режим")
                self._modes().pop(symbol, None)
                if await self._detect_mode(symbol) != (idx != 0):
                    continue
            if exc is not None:
                raise exc
            return resp

    async def find_order(self, symbol: str, client_id: str) -> Optional[Dict]:
        """Ордер по orderLinkId: order_view, None — биржа такого ордера не знает.
        Биржа не ответила — исключение: «не знаем» не путать с «ордера нет»."""
        for fetch in (self._client.get_open_orders, self._client.get_order_history):
            resp = await self._run(lambda: fetch(category="linear", symbol=symbol, orderLinkId=client_id))
            if resp.get("retCode") != 0:
                raise RuntimeError(f"Bybit: поиск ордера {client_id}: {resp.get('retMsg')}")
            rows = resp.get("result", {}).get("list", [])
            if rows:
                return order_view(rows[0])
        return None

    async def _send(self, symbol: str, pos_side: str, client_id: Optional[str], **kw) -> Dict:
        """Рыночный ордер. Ответа нет (таймаут, обрыв) — ищем ордер по client_id: исполнился —
        ответ как при успехе (с _fill — цена исполнения), не нашли — _uncertain: исход неизвестен,
        отправлять заново нельзя, пока не проверим ключ. Отказ биржи (InvalidRequestError) — как раньше."""
        if client_id:
            kw["orderLinkId"] = client_id
        try:
            return await self._place_order(symbol, pos_side, **kw)
        except InvalidRequestError:
            raise
        except Exception as e:
            if not client_id:
                raise
            logger.warning(f"[Bybit] {symbol}: нет ответа на ордер {client_id} ({e}) — ищу его на бирже")
            return await self._resolve(symbol, client_id, e)

    async def _resolve(self, symbol: str, client_id: str, cause: Exception) -> Dict:
        last_err: Optional[Exception] = None
        for i in range(LOOKUP_TRIES):
            await asyncio.sleep(LOOKUP_PAUSE_SEC)
            try:
                found = await self.find_order(symbol, client_id)
            except Exception as e:
                last_err = e
                continue
            if found and found["filled"]:
                logger.info(f"[Bybit] {symbol}: ордер {client_id} исполнен ({found['qty']:g} @ {found['avg_price']})")
                return {"retCode": 0, "result": {"orderId": found["order_id"]}, "_fill": found}
            if found and found["final"]:
                return {"retCode": -1, "retMsg": f"ордер {client_id} не исполнен: {found['status']}"}
        why = f"поиск ордера не ответил: {last_err}" if last_err else "ордер на бирже не найден"
        return {"retCode": -1, "_uncertain": True,
                "retMsg": f"Bybit не ответил на ордер {client_id} ({cause}); {why} — исход неизвестен"}

    async def _instrument(self, symbol: str) -> Optional[Tuple[Decimal, Decimal, Decimal]]:
        key = f"{'test' if self._testnet else 'main'}:{symbol}"
        if key not in self._instruments:
            resp = await self._run(lambda: self._client.get_instruments_info(category="linear", symbol=symbol))
            rows = resp.get("result", {}).get("list", []) if resp.get("retCode") == 0 else []
            if not rows:
                logger.error(f"[Bybit] get_instruments_info failed for {symbol}: {resp.get('retMsg')}")
                return None
            lot, price = rows[0]["lotSizeFilter"], rows[0]["priceFilter"]
            self._instruments[key] = (Decimal(lot["qtyStep"]), Decimal(lot["minOrderQty"]), Decimal(price["tickSize"]))
        return self._instruments[key]

    async def _qty_for_usdt(self, symbol: str, amount_usdt: float, price: float) -> Tuple[Optional[str], str]:
        """Объём в монетах, округлённый вниз до qtyStep. Bybit отклоняет qty
        не кратный шагу лота. Возвращает (qty, ошибка)."""
        inst = await self._instrument(symbol)
        if not inst:
            return None, f"No instrument info for {symbol}"
        step, min_qty, _ = inst
        qty = (Decimal(str(amount_usdt)) / Decimal(str(price)) / step).to_integral_value(ROUND_DOWN) * step
        if qty < min_qty:
            return None, (f"{amount_usdt:.2f} USDT < минимального лота {symbol}: "
                          f"{min_qty} ≈ {float(min_qty) * price:.2f} USDT")
        return format(qty.normalize(), "f"), ""

    async def _price_str(self, symbol: str, price: float) -> str:
        inst = await self._instrument(symbol)
        if not inst:
            return str(round(price, 8))
        tick = inst[2]
        return format(((Decimal(str(price)) / tick).to_integral_value() * tick).normalize(), "f")

    async def _ensure_leverage(self, symbol: str, leverage: int) -> Optional[str]:
        """Плечо монеты на аккаунте = плечу бота. В place_order плечо не передаётся (Bybit
        берёт настройку монеты), а с плечом, оставленным в аккаунте (например 50x),
        ликвидация может прийти раньше стопа бота. None — ок, строка — ошибка: не входим."""
        lev = str(int(leverage))
        try:
            resp = await self._run(lambda: self._client.set_leverage(
                category="linear", symbol=symbol, buyLeverage=lev, sellLeverage=lev))
            code, msg = resp.get("retCode"), resp.get("retMsg")
        except Exception as e:  # pybit бросает исключение на retCode != 0
            code, msg = (110043 if "110043" in str(e) else None), str(e)
        if code in (0, 110043):  # 110043 — плечо уже такое
            return None
        logger.error(f"[Bybit] set_leverage {symbol} {lev}x failed: {msg}")
        return f"не удалось выставить плечо {lev}x на Bybit: {msg}"

    async def _run(self, fn):
        return await run_exchange(fn)

    def _side(self, side: str) -> str:
        return "Buy" if side.lower() == "long" else "Sell"

    def _opposite_side(self, side: str) -> str:
        return "Sell" if side.lower() == "long" else "Buy"

    async def _position_rows(self, symbol: str, side: Optional[str] = None) -> list:
        """Строки позиций по монете; в режиме хеджа — только нужной стороны."""
        response = await self._run(
            lambda: self._client.get_positions(category="linear", symbol=symbol)
        )
        if response.get("retCode") != 0:
            logger.error(f"[Bybit] get_positions failed: {response.get('retMsg')}")
            return []
        rows = response.get("result", {}).get("list", [])
        if side:
            idx = await self._idx(symbol, side)
            if idx:
                rows = [r for r in rows if r.get("positionIdx") == idx]
        return rows

    async def _get_avg_price(self, symbol: str, side: Optional[str] = None) -> Optional[float]:
        for row in await self._position_rows(symbol, side):
            avg_price = row.get("avgPrice")
            if avg_price and float(avg_price) > 0:
                return float(avg_price)
        return None

    async def _push_stop_and_tp(
        self, symbol: str, side: str, avg_price: float, sl_percent: Optional[float], tp_percent: Optional[float]
    ) -> Dict:
        is_long = side.lower() == "long"
        params: Dict = {"category": "linear", "symbol": symbol, "positionIdx": await self._idx(symbol, side)}

        if sl_percent is not None:
            sl_price = avg_price * (1 - sl_percent / 100) if is_long else avg_price * (1 + sl_percent / 100)
            params["stopLoss"] = await self._price_str(symbol, sl_price)
        if tp_percent is not None:
            tp_price = avg_price * (1 + tp_percent / 100) if is_long else avg_price * (1 - tp_percent / 100)
            params["takeProfit"] = await self._price_str(symbol, tp_price)

        if "stopLoss" not in params and "takeProfit" not in params:
            return {"success": True}

        response = await self._run(lambda: self._client.set_trading_stop(**params))
        if response.get("retCode") != 0:
            logger.error(f"[Bybit] set_trading_stop failed: {response.get('retMsg')}")
            return {"success": False, "error": response.get("retMsg")}
        return {"success": True}

    async def open_position(
        self,
        symbol: str,
        side: str,
        order_volume_usdt: float,
        leverage: int,
        sl_percent: float,
        tp_percent: float,
        client_id: Optional[str] = None,
    ) -> Dict:
        # Size against the current ticker, not get_positions() — there's no
        # position yet (that's what we're about to open), and querying it
        # here would either return nothing or, worse, another bot's position
        # on the same symbol/account.
        ticker = await self._run(lambda: self._client.get_tickers(category="linear", symbol=symbol))
        if ticker.get("retCode") != 0 or not ticker.get("result", {}).get("list"):
            return {"success": False, "error": "Failed to get ticker for qty sizing"}
        last_price = float(ticker["result"]["list"][0]["lastPrice"])
        qty, err = await self._qty_for_usdt(symbol, order_volume_usdt, last_price)
        if qty is None:
            logger.error(f"[Bybit] open_position: {err}")
            return {"success": False, "error": err}
        await self._prepare_entry_mode(symbol)
        lev_err = await self._ensure_leverage(symbol, leverage)
        if lev_err:
            return {"success": False, "error": lev_err}

        order_result = await self._send(symbol, side, client_id, side=self._side(side), orderType="Market", qty=qty)
        if order_result.get("retCode") != 0:
            logger.error(f"[Bybit] open_position failed: {order_result.get('retMsg')}")
            return {"success": False, "error": order_result.get("retMsg"),
                    "uncertain": bool(order_result.get("_uncertain"))}

        order_id = order_result.get("result", {}).get("orderId")

        avg_price = await self._get_avg_price(symbol, side)
        if avg_price:
            await self._push_stop_and_tp(symbol, side, avg_price, sl_percent, tp_percent)
        else:
            logger.warning(f"[Bybit] Could not fetch avgPrice for {symbol} after open — SL/TP not set")

        return {"success": True, "orderId": order_id, "symbol": symbol, "side": side}

    async def add_to_position(self, symbol: str, side: str, amount_usdt: float,
                              client_id: Optional[str] = None) -> Dict:
        ticker = await self._run(lambda: self._client.get_tickers(category="linear", symbol=symbol))
        if ticker.get("retCode") != 0 or not ticker.get("result", {}).get("list"):
            return {"success": False, "error": "Failed to get ticker for qty sizing"}
        last_price = float(ticker["result"]["list"][0]["lastPrice"])
        qty, err = await self._qty_for_usdt(symbol, amount_usdt, last_price)
        if qty is None:
            logger.error(f"[Bybit] add_to_position: {err}")
            return {"success": False, "error": err}

        order_result = await self._send(symbol, side, client_id, side=self._side(side), orderType="Market", qty=qty)
        if order_result.get("retCode") != 0:
            logger.error(f"[Bybit] add_to_position failed: {order_result.get('retMsg')}")
            return {"success": False, "error": order_result.get("retMsg"),
                    "uncertain": bool(order_result.get("_uncertain"))}

        res = {
            "success": True,
            "orderId": order_result.get("result", {}).get("orderId"),
            "symbol": symbol,
            "side": side,
            "quantity": amount_usdt,
        }
        fill = order_result.get("_fill")
        if fill and fill.get("avg_price"):
            res["fill_price"] = fill["avg_price"]
        return res

    async def close_position(self, symbol: str, side: str, quantity: Optional[float] = None) -> Dict:
        if quantity is None:
            pos = await self.get_position(symbol, side)
            if pos is None:
                return {"success": False, "error": "Bybit не отдал позицию — закрытие не отправлено"}
            if pos[0] <= 0:
                # Уже закрыта на бирже (биржевой стоп/тейк, вручную) — цель достигнута
                return {"success": True, "symbol": symbol, "already_closed": True}
            qty = format(Decimal(str(pos[0])).normalize(), "f")
        else:
            qty = quantity

        order_result = await self._place_order(
            symbol, side, side=self._opposite_side(side), orderType="Market", qty=str(qty), reduceOnly=True)
        if order_result.get("retCode") != 0:
            logger.error(f"[Bybit] close_position failed: {order_result.get('retMsg')}")
            return {"success": False, "error": order_result.get("retMsg")}

        return {"success": True, "symbol": symbol}

    async def get_position(self, symbol: str, side: str) -> Optional[Tuple[float, float]]:
        """(размер в монетах, средняя цена) позиции стороны side; (0, 0) — позиции нет.
        None — биржа не ответила (сеть, ключ): «не знаем» не путать с «позиции нет»."""
        try:
            response = await self._run(
                lambda: self._client.get_positions(category="linear", symbol=symbol)
            )
        except Exception as e:  # pybit бросает InvalidRequestError на retCode != 0
            logger.error(f"[Bybit] get_positions {symbol}: {e}")
            return None
        if response.get("retCode") != 0:
            logger.error(f"[Bybit] get_positions failed: {response.get('retMsg')}")
            return None
        wanted = self._side(side)
        size = value = 0.0
        for row in response.get("result", {}).get("list", []):
            if row.get("side") == wanted and row.get("size") and float(row["size"]) > 0:
                qty = float(row["size"])
                size += qty
                value += qty * float(row.get("avgPrice") or 0)
        return size, (value / size if size else 0.0)

    @staticmethod
    def _position_row(r: Dict) -> Dict:
        return {
            "symbol": r["symbol"], "side": "LONG" if r.get("side") == "Buy" else "SHORT",
            "size": float(r["size"]), "avg_price": float(r.get("avgPrice") or 0),
            "mark_price": float(r.get("markPrice") or 0), "value_usdt": float(r.get("positionValue") or 0),
            "unrealized_pnl": float(r.get("unrealisedPnl") or 0), "leverage": r.get("leverage"),
            "liq_price": float(r.get("liqPrice") or 0) or None,
            "stop_loss": float(r.get("stopLoss") or 0) or None,
            "take_profit": float(r.get("takeProfit") or 0) or None,
            "opened_at_ms": int(r.get("createdTime") or 0) or None,
        }

    async def open_positions(self) -> Dict:
        """Открытые USDT-перпы счёта (включая ручные). Только чтение.
        {"ok": True, "positions": [...]} или {"ok": False, "error"}."""
        try:
            resp = await self._run(lambda: self._client.get_positions(category="linear", settleCoin="USDT"))
        except Exception as e:
            return {"ok": False, "error": str(e)[:300]}
        if resp.get("retCode") != 0:
            return {"ok": False, "error": resp.get("retMsg")}
        rows = [r for r in resp.get("result", {}).get("list", []) if r.get("size") and float(r["size"]) > 0]
        return {"ok": True, "positions": [self._position_row(r) for r in rows]}

    async def wallet_balance(self) -> Dict:
        """Баланс счёта в USDT: единый счёт (UNIFIED), для классического — CONTRACT/USDT.
        equity — с нереализованным PnL, wallet — без него, available — свободно под новые позиции."""
        def num(x):
            try:
                return float(x)
            except (TypeError, ValueError):
                return None
        try:
            resp = await self._run(lambda: self._client.get_wallet_balance(accountType="UNIFIED"))
            if resp.get("retCode") == 0 and resp.get("result", {}).get("list"):
                a = resp["result"]["list"][0]
                return {"ok": True, "account_type": "UNIFIED", "equity": num(a.get("totalEquity")),
                        "wallet": num(a.get("totalWalletBalance")), "available": num(a.get("totalAvailableBalance")),
                        "unrealized_pnl": num(a.get("totalPerpUPL")), "margin": num(a.get("totalInitialMargin"))}
            resp = await self._run(lambda: self._client.get_wallet_balance(accountType="CONTRACT", coin="USDT"))
        except Exception as e:
            return {"ok": False, "error": str(e)[:300]}
        if resp.get("retCode") != 0 or not resp.get("result", {}).get("list"):
            return {"ok": False, "error": resp.get("retMsg") or "пустой ответ"}
        coin = next((c for c in resp["result"]["list"][0].get("coin", []) if c.get("coin") == "USDT"), {})
        return {"ok": True, "account_type": "CONTRACT", "equity": num(coin.get("equity")),
                "wallet": num(coin.get("walletBalance")), "available": num(coin.get("availableToWithdraw")),
                "unrealized_pnl": num(coin.get("unrealisedPnl")), "margin": num(coin.get("totalPositionIM"))}

    async def other_wallets(self) -> Dict:
        """Деньги вне торгового счёта (в equity не входят): счёт финансирования (FUND) и Bybit Earn
        (гибкие сбережения и on-chain). Количество монет, без оценки в $ — её делает вызывающий.
        Нужны права ключа на чтение: Wallet (финансирование) и Earn. Нет прав — ошибка своего раздела."""
        def num(x):
            try:
                return float(x)
            except (TypeError, ValueError):
                return 0.0

        def denied(e: Exception) -> str:
            t = str(e)
            if "10005" in t or "ermission" in t:
                return "у ключа нет права на чтение этого раздела"
            return t[:200]

        out: Dict = {}
        try:
            r = await self._run(lambda: self._client.get_coins_balance(accountType="FUND"))
            coins = [{"coin": c["coin"], "amount": num(c.get("walletBalance"))}
                     for c in (r.get("result") or {}).get("balance") or [] if num(c.get("walletBalance")) > 0]
            out["funding"] = {"ok": True, "coins": coins}
        except Exception as e:
            out["funding"] = {"ok": False, "coins": [], "error": denied(e)}

        earn, errors = {}, []
        for category in ("FlexibleSaving", "OnChain"):
            try:
                r = await self._run(lambda c=category: self._client._submit_request(
                    method="GET", path=f"{self._client.endpoint}/v5/earn/position", query={"category": c}, auth=True))
                for p in (r.get("result") or {}).get("list") or []:
                    amt = num(p.get("amount")) + num(p.get("claimableYield"))
                    if amt > 0:
                        earn[p["coin"]] = earn.get(p["coin"], 0.0) + amt
            except Exception as e:
                errors.append(denied(e))
        coins = [{"coin": c, "amount": a} for c, a in earn.items()]
        out["earn"] = ({"ok": True, "coins": coins} if len(errors) < 2
                       else {"ok": False, "coins": [], "error": errors[0]})
        return out

    async def account_overview(self, days: int = 30, now_ms: Optional[int] = None) -> Dict:
        """Всё, что видно на счёте: открытые позиции (включая ручные) и закрытые сделки
        за days дней (Bybit closed-pnl, окнами по 7 дней — больше API за раз не отдаёт).
        Только чтение. Ошибка API — {"ok": False, "error"}."""
        import time as _time
        now_ms = now_ms or int(_time.time() * 1000)
        week = 7 * 24 * 3600 * 1000
        try:
            pos = await self.open_positions()
            if not pos["ok"]:
                return pos
            positions = pos["positions"]

            closed = []
            end = now_ms
            start_limit = now_ms - days * 24 * 3600 * 1000
            while end > start_limit:
                start = max(start_limit, end - week)
                cursor = None
                for _ in range(20):  # страницы по 100 внутри окна
                    kw = {"category": "linear", "startTime": start, "endTime": end, "limit": 100}
                    if cursor:
                        kw["cursor"] = cursor
                    resp = await self._run(lambda kw=kw: self._client.get_closed_pnl(**kw))
                    if resp.get("retCode") != 0:
                        return {"ok": False, "error": resp.get("retMsg")}
                    result = resp.get("result", {})
                    for r in result.get("list", []):
                        closed.append({
                            "symbol": r["symbol"],
                            # side в closed-pnl — сторона ЗАКРЫВАЮЩЕГО ордера: Sell закрывает лонг
                            "side": "LONG" if r.get("side") == "Sell" else "SHORT",
                            "qty": float(r.get("qty") or 0),
                            "entry_price": float(r.get("avgEntryPrice") or 0),
                            "exit_price": float(r.get("avgExitPrice") or 0),
                            "value_usdt": float(r.get("cumEntryValue") or 0),
                            "pnl": float(r.get("closedPnl") or 0),
                            "leverage": r.get("leverage"),
                            "closed_at_ms": int(r.get("updatedTime") or r.get("createdTime") or 0),
                        })
                    cursor = result.get("nextPageCursor")
                    if not cursor:
                        break
                end = start
        except Exception as e:
            return {"ok": False, "error": str(e)[:300]}
        closed.sort(key=lambda c: -c["closed_at_ms"])
        return {"ok": True, "positions": positions, "closed": closed, "days": days}

    async def api_key_info(self) -> Dict:
        """Права ключа (/v5/user/query-api): {"ok", "info"} — result ответа, или {"ok": False, "error"}."""
        for attempt in (1, 2):
            try:
                info = await self._run(lambda: self._client.get_api_key_information())
                break
            except Exception as e:
                if attempt == 1 and "10002" in str(e):  # часы ушли — перемерить и повторить
                    await self._run(bybit_clock.sync)
                    continue
                return {"ok": False, "error": str(e)[:300]}
        if info.get("retCode") != 0:
            return {"ok": False, "error": info.get("retMsg") or "Bybit отклонил запрос"}
        return {"ok": True, "info": info.get("result") or {}}

    async def check_key(self) -> Dict:
        """Проверка ключа: работает ли, только ли чтение, какие позиции видны."""
        try:
            info = await self._run(lambda: self._client.get_api_key_information())
            positions = await self._run(lambda: self._client.get_positions(category="linear", settleCoin="USDT"))
        except Exception as e:
            if "10002" in str(e):  # часы ушли с последнего замера — перемерить и повторить
                await self._run(bybit_clock.sync)
                try:
                    info = await self._run(lambda: self._client.get_api_key_information())
                    positions = await self._run(lambda: self._client.get_positions(category="linear", settleCoin="USDT"))
                except Exception as e2:
                    return {"ok": False, "error": str(e2)[:300]}
            else:
                return {"ok": False, "error": str(e)[:300]}
        if info.get("retCode") != 0 or positions.get("retCode") != 0:
            return {"ok": False, "error": info.get("retMsg") or positions.get("retMsg")}
        rows = [
            {"symbol": r["symbol"], "side": "LONG" if r.get("side") == "Buy" else "SHORT",
             "size": float(r["size"]), "avg_price": float(r.get("avgPrice") or 0)}
            for r in positions.get("result", {}).get("list", []) if r.get("size") and float(r["size"]) > 0
        ]
        return {"ok": True, "read_only": info.get("result", {}).get("readOnly") == 1, "positions": rows}

    async def get_open_position_size(self, symbol: str, side: str) -> Optional[float]:
        pos = await self.get_position(symbol, side)
        return None if pos is None else pos[0]

    async def update_stop_and_tp(
        self,
        symbol: str,
        side: str,
        sl_percent: float,
        tp_percent: Optional[float] = None,
    ) -> Dict:
        avg_price = await self._get_avg_price(symbol, side)
        if not avg_price:
            return {"success": False, "error": "No open position to update stop/tp for"}
        return await self._push_stop_and_tp(symbol, side, avg_price, sl_percent, tp_percent)
