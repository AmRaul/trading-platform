"""
Cryptorg для терминала: команды — вебхук Ghost Bot (через CryptorgExecutorAdapter, с подтверждением
позицией на бирже), чтение счёта — ключ Bybit «только чтение» субаккаунта «Bybit-ликвидность».

Что умеет вебхук: вход по рынку со SL/TP в %, добор по рынку, закрытие позиции целиком, новые SL/TP в %.
Лимитных ордеров, отмены, переноса ордера и частичного закрытия нет — capabilities говорит фронту,
какие кнопки показывать. Без ключа чтения терминал Cryptorg не работает: ни цены, ни позиции,
ни подтверждения команды.
"""
from typing import Dict, Optional

from app.adapters.bybit_terminal import BybitTerminalAdapter
from app.adapters.cryptorg_executor import CryptorgExecutorAdapter
from app.domain.terminal.orders import OrderRequest, validate_order

CAPABILITIES = {"limit": False, "cancel": False, "amend": False, "partial_close": False}
NO_READER = "у аккаунта Cryptorg нет ключа Bybit «только чтение» — терминал не видит счёт"


def pct_from(price: float, level: Optional[float]) -> Optional[float]:
    """Расстояние уровня от цены в % (положительное) — так Cryptorg принимает SL/TP."""
    if not level:
        return None
    return round(abs(level - price) / price * 100, 4)


class CryptorgTerminalAdapter:
    capabilities = CAPABILITIES

    def __init__(self, executor: CryptorgExecutorAdapter, reader: Optional[BybitTerminalAdapter]):
        self._ex = executor
        self._reader = reader

    async def last_price(self, symbol: str) -> Optional[float]:
        return await self._reader.last_price(symbol) if self._reader else None

    async def mark_price(self, symbol: str) -> Optional[float]:
        return await self._reader.mark_price(symbol) if self._reader else None

    async def wallet_balance(self) -> Dict:
        return await self._reader.wallet_balance() if self._reader else {"ok": False, "error": NO_READER}

    async def open_positions(self) -> Dict:
        return await self._reader.open_positions() if self._reader else {"ok": False, "error": NO_READER}

    async def open_orders(self, symbol: Optional[str] = None) -> Dict:
        return await self._reader.open_orders(symbol) if self._reader else {"ok": False, "error": NO_READER}

    async def _position_row(self, symbol: str, side: str) -> Optional[Dict]:
        pos = await self._reader.open_positions()
        if not pos.get("ok"):
            return None
        return next((p for p in pos["positions"] if p["symbol"] == symbol and p["side"] == side), None)

    async def place(self, req: OrderRequest) -> Dict:
        if not self._reader:
            return {"success": False, "error": NO_READER}
        if req.order_type != "market":
            return {"success": False, "error": "Cryptorg принимает только ордера по рынку"}
        last = await self._reader.last_price(req.symbol)
        if not last:
            return {"success": False, "error": f"нет цены {req.symbol} на Bybit"}
        errors = validate_order(req, last)
        if errors:
            return {"success": False, "error": "; ".join(errors)}
        existing = await self._position_row(req.symbol, req.side)
        if existing:  # вебхук «open» по монете с позицией усреднил бы её — значит, это добор
            res = await self._ex.add_to_position(req.symbol, req.side.lower(), req.amount_usdt)
            if res.get("success") and (req.stop_loss or req.take_profit):
                avg = res.get("avg_price") or existing["avg_price"]
                sl = pct_from(avg, req.stop_loss or existing.get("stop_loss"))
                tp = pct_from(avg, req.take_profit or existing.get("take_profit"))
                await self._ex.update_stop_and_tp(req.symbol, req.side.lower(), sl, tp)
        else:
            res = await self._ex.open_position(req.symbol, req.side.lower(), req.amount_usdt, req.leverage,
                                               pct_from(last, req.stop_loss), pct_from(last, req.take_profit))
        if not res.get("success"):
            return {"success": False, "error": res.get("error") or "Cryptorg не принял команду"}
        return {"success": True, "order_id": None, "qty": res.get("exchange_size"), "price": res.get("avg_price")}

    async def cancel(self, symbol: str, order_id: str) -> Dict:
        return {"success": False, "error": "Cryptorg: отмена ордеров через вебхук недоступна"}

    async def amend_price(self, symbol: str, order_id: str, price: float) -> Dict:
        return {"success": False, "error": "Cryptorg: перенос ордеров через вебхук недоступен"}

    async def set_stops(self, symbol: str, side: str, stop_loss: Optional[float],
                        take_profit: Optional[float]) -> Dict:
        """None — оставить как есть, 0 — снять. Вебхук задаёт оба уровня сразу, поэтому
        неизменяемый берётся с биржи; % считаются от средней цены позиции."""
        if not self._reader:
            return {"success": False, "error": NO_READER}
        p = await self._position_row(symbol, side)
        if not p:
            return {"success": False, "error": f"нет открытой позиции {symbol} {side}"}
        sl = p.get("stop_loss") if stop_loss is None else (stop_loss or None)
        tp = p.get("take_profit") if take_profit is None else (take_profit or None)
        avg = p["avg_price"]
        res = await self._ex.update_stop_and_tp(symbol, side.lower(), pct_from(avg, sl), pct_from(avg, tp))
        return {"success": bool(res and res.get("success")), "error": (res or {}).get("error")}

    async def close(self, symbol: str, side: str, fraction: float = 1.0, price: Optional[float] = None) -> Dict:
        if price is not None:
            return {"success": False, "error": "Cryptorg закрывает только по рынку"}
        if fraction < 1:
            return {"success": False, "error": "Cryptorg закрывает позицию только целиком"}
        res = await self._ex.close_position(symbol, side.lower())
        return {"success": bool(res.get("success")), "error": res.get("error")}
