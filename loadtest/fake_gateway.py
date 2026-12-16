"""Шлюз бирж с поддельной биржей — только для нагрузочного теста (в прод не попадает).

Как настоящий pybit: вызов биржи занимает поток пула бирж на ~0,3 с (time.sleep в run_exchange),
ответы — в формате настоящих адаптеров. Личный поток: «подключился», дальше изредка «счёт изменился».
"""
import asyncio
import random
import sys
import time

sys.path.insert(0, "/app")

from app.core.exchange_pool import run_exchange  # noqa: E402
from app.gateway import ops, streams  # noqa: E402

DELAY_SEC = 0.3


def _wait():
    time.sleep(DELAY_SEC * random.uniform(0.7, 1.3))


class FakeExchange:
    async def wallet_balance(self):
        await run_exchange(_wait)
        return {"ok": True, "account_type": "UNIFIED", "equity": 1234.5, "wallet": 1200.0, "available": 900.0,
                "unrealized_pnl": 34.5, "margin": 300.0}

    async def open_positions(self):
        await run_exchange(_wait)
        return {"ok": True, "positions": [
            {"symbol": "BTCUSDT", "side": "LONG", "size": 0.01, "avg_price": 95000.0, "mark_price": 96000.0,
             "value_usdt": 960.0, "unrealized_pnl": 10.0, "leverage": "3", "liq_price": None,
             "stop_loss": 90000.0, "take_profit": None, "opened_at_ms": 1765000000000}]}

    async def open_orders(self, symbol=None):
        await run_exchange(_wait)
        return {"ok": True, "orders": [
            {"order_id": "o1", "client_id": None, "symbol": "BTCUSDT", "side": "Buy", "position_side": "LONG",
             "type": "limit", "price": 90000.0, "qty": 0.01, "filled_qty": None, "trigger_price": None,
             "reduce_only": False, "kind": None, "stop_loss": None, "take_profit": None, "status": "New",
             "created_ms": 1765000000000}]}

    async def other_wallets(self):
        await run_exchange(_wait)
        return {"funding": {"ok": True, "coins": [{"coin": "USDT", "amount": 50.0}]}}


ops.build_terminal = lambda exchange, acc: FakeExchange()
ops.build_reader = lambda exchange, acc: FakeExchange()


async def fake_stream(key, user_id, on_event, on_live, label):
    on_live(True)
    while True:
        await asyncio.sleep(random.uniform(30, 90))
        on_event()


streams.run_local = fake_stream

if __name__ == "__main__":
    from app.gateway.__main__ import main
    asyncio.run(main())
