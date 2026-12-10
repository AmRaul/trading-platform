from typing import Dict, Optional, Protocol, runtime_checkable

from app.domain.terminal.orders import OrderRequest


@runtime_checkable
class TerminalExchange(Protocol):
    """Счёт биржи для ручной торговли из терминала (без бота).

    Отдельно от ExchangeExecutor: тот заточен под бота (вход, добор, выход по рынку),
    терминалу нужны лимитные ордера, отмена, перенос, SL/TP по цене и снимок счёта.
    Все методы возвращают dict с success/ok и error — исключения биржи наружу не летят.
    """

    async def last_price(self, symbol: str) -> Optional[float]: ...

    async def mark_price(self, symbol: str) -> Optional[float]: ...

    async def wallet_balance(self) -> Dict: ...

    async def open_positions(self) -> Dict: ...

    async def open_orders(self, symbol: Optional[str] = None) -> Dict: ...

    async def place(self, req: OrderRequest) -> Dict: ...

    async def cancel(self, symbol: str, order_id: str) -> Dict: ...

    async def amend_price(self, symbol: str, order_id: str, price: float) -> Dict: ...

    async def set_stops(self, symbol: str, side: str, stop_loss: Optional[float],
                        take_profit: Optional[float]) -> Dict: ...

    async def close(self, symbol: str, side: str, fraction: float = 1.0, price: Optional[float] = None) -> Dict: ...
