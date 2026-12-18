"""
Исполнение корзины «моментум между монетами» (bot_type=basket): domain/trading/basket.py решает,
раннер исполняет и пишет в БД. Используется StrategyEngine; ведёт планировщик BasketScheduler.

Каждая нога корзины — обычная Position/Order/Trade со своим symbol и side. Состав корзины,
время ребалансировок и последние оценки — Bot.runtime_state (переживает рестарт).
Пока только exchange=paper: на реальной бирже нет защиты от частично исполненной ребалансировки.
Funding в PnL не учитывается (paper его не моделирует) — в бэктесте он учтён.
"""
import asyncio
import logging
import time
from datetime import datetime
from typing import Dict, List, Optional

from sqlalchemy import select

from app.application.signals.check_entry_signal import INTERVAL_MS
from app.core.redis import delete_position_state, set_position_state
from app.domain.signals.entry_signal import closed_candles
from app.domain.trading.basket import (
    LONG, SHORT, BasketTargets, leg_pnl, leg_usdt, next_rebalance_ms, plan, targets,
)
from app.models import Order, Position, Trade

logger = logging.getLogger(__name__)

STATE = "BASKET"
KLINES_EXTRA = 10          # запас дневок сверх нужной истории
CONCURRENCY = 5            # одновременных запросов к бирже при загрузке свечей и цен


class BasketRunner:
    def __init__(self, engine):
        self.engine = engine
        self.positions: Dict[str, Position] = {}

    @property
    def bot(self):
        return self.engine.bot

    @property
    def db(self):
        return self.engine.db

    @property
    def cfg(self) -> Dict:
        return self.bot.config.get("basket") or {}

    @property
    def state(self) -> Dict:
        return dict(self.bot.runtime_state or {})

    async def load(self):
        result = await self.db.execute(
            select(Position).where(Position.bot_id == self.bot.id, Position.is_open == True)  # noqa: E712
        )
        self.positions = {p.symbol: p for p in result.scalars().all()}

    # --- запуск / остановка ---

    async def launch(self, now_ms: Optional[int] = None) -> Dict:
        if self.bot.exchange != "paper":
            return {"success": False, "error": "Корзина пока запускается только в бумажном режиме (paper)"}
        if self.bot.state != "IDLE":
            return {"success": False, "error": "Bot not in IDLE state"}
        self.bot.state = STATE
        self.bot.started_at = datetime.utcnow()
        self.bot.runtime_state = {"next_rebalance_ms": 0, "rebalances": 0}
        await self.db.commit()
        return await self.rebalance(now_ms)

    async def manual_close(self) -> Dict:
        if self.bot.state != STATE:
            return {"success": False, "error": "Корзина не запущена"}
        prices = await self._prices(list(self.positions))
        missing = sorted(s for s in self.positions if s not in prices)
        if missing:
            return {"success": False, "error": f"нет цены: {', '.join(missing)} — повторите закрытие"}
        pnl = 0.0
        for sym in list(self.positions):
            pnl += await self._close(sym, prices.get(sym), "MANUAL_CLOSE")
        self.bot.state = "IDLE"
        self.bot.stopped_at = datetime.utcnow()
        self.bot.runtime_state = {**self.state, "next_rebalance_ms": None, "longs": [], "shorts": []}
        await self.db.commit()
        await delete_position_state(str(self.bot.id))
        return {"success": True, "pnl": pnl}

    # --- работа планировщика ---

    def due(self, now_ms: int) -> bool:
        nxt = self.state.get("next_rebalance_ms")
        return self.bot.state == STATE and nxt is not None and now_ms >= nxt

    async def rebalance(self, now_ms: Optional[int] = None) -> Dict:
        """Пересчитать рейтинг по закрытым дневкам и переложить корзину."""
        now_ms = now_ms or int(time.time() * 1000)
        symbols: List[str] = self.cfg.get("symbols", [])
        closes = await self._closes(symbols, now_ms)
        new = targets(closes, self.cfg)
        st = self.state
        if new is None:
            # мало данных (биржа не отдала свечи) — повтор через час, корзину не трогаем
            st.update(next_rebalance_ms=now_ms + 3_600_000, last_error="мало монет с историей — повтор через час")
            self.bot.runtime_state = st
            await self.db.commit()
            logger.warning(f"[BASKET] bot={self.bot.id} rebalance skipped: {len(closes)} монет со свечами")
            return {"success": False, "error": st["last_error"]}

        held = {s: p.side for s, p in self.positions.items()}
        to_close, to_open = plan(held, new, st.get("k"))
        prices = await self._prices([s for s, _ in to_close] + [s for s, _ in to_open])
        missing = sorted({s for s, _ in to_close + to_open if s not in prices})
        if missing:
            # без цены нельзя ни честно закрыть ногу, ни открыть — повтор через 10 минут, корзину не трогаем
            st.update(next_rebalance_ms=now_ms + 600_000, last_error=f"нет цены: {', '.join(missing)} — повтор через 10 минут")
            self.bot.runtime_state = st
            await self.db.commit()
            logger.warning(f"[BASKET] bot={self.bot.id} rebalance postponed, no price: {missing}")
            return {"success": False, "error": st["last_error"]}
        realized = 0.0
        for sym, _ in to_close:
            realized += await self._close(sym, prices.get(sym), "BASKET_REBALANCE")
        usdt = leg_usdt(self.bot.config.get("entry_size_usdt", 0), new.k)
        failed = []
        for sym, side in to_open:
            if not await self._open(sym, side, usdt, prices.get(sym)):
                failed.append(sym)

        st.update(
            k=new.k, longs=new.longs, shorts=new.shorts, leg_usdt=usdt,
            scores={s: round(v * 100, 2) for s, v in sorted(new.scores.items(), key=lambda kv: -kv[1])},
            skipped=new.skipped, failed_opens=failed, last_error=None,
            last_rebalance_ms=now_ms, next_rebalance_ms=next_rebalance_ms(now_ms, self.cfg.get("rebalance_days", 7)),
            rebalances=st.get("rebalances", 0) + 1,
            realized=round(st.get("realized", 0.0) + realized, 4),
        )
        self.bot.runtime_state = st
        await self.db.commit()
        logger.info(f"[BASKET] bot={self.bot.id} rebalanced: long={new.longs} short={new.shorts} "
                    f"closed={len(to_close)} opened={len(to_open) - len(failed)} failed={failed}")
        await self.publish_marks(prices)
        return {"success": True, "longs": new.longs, "shorts": new.shorts,
                "closed": [s for s, _ in to_close], "opened": [s for s, _ in to_open if s not in failed],
                "failed": failed}

    async def publish_marks(self, prices: Optional[Dict[str, float]] = None):
        """Нереализованный PnL ног — в Redis для списка ботов (БД не трогаем)."""
        prices = {**(prices or {}), **await self._prices([s for s in self.positions if s not in (prices or {})])}
        await set_position_state(str(self.bot.id), {
            "bot_id": self.bot.id, "symbol": self.bot.symbol, "state": STATE, "basket": self.snapshot(prices),
        })

    def snapshot(self, prices: Dict[str, float]) -> Dict:
        legs, total = [], 0.0
        for sym, p in sorted(self.positions.items(), key=lambda kv: (kv[1].side, kv[0])):
            price = prices.get(sym)
            u = leg_pnl(p.side, p.total_size, p.average_price, price, 0.0)[0] if price else None
            total += u or 0.0
            legs.append({"symbol": sym, "side": p.side, "size_usdt": p.total_size, "entry_price": p.average_price,
                         "price": price, "unrealized_pnl": round(u, 4) if u is not None else None})
        return {**self.state, "legs": legs, "unrealized_pnl": round(total, 4), "marked_at_ms": int(time.time() * 1000)}

    # --- биржа ---

    async def _closes(self, symbols: List[str], now_ms: int) -> Dict[str, List[float]]:
        limit = max(self.cfg.get("min_history_days", 90), self.cfg.get("lookback_days", 28) + 1) + KLINES_EXTRA
        sem = asyncio.Semaphore(CONCURRENCY)

        async def one(sym):
            async with sem:
                try:
                    raw = await self.engine._market.get_klines(sym, "D", limit)
                except Exception as e:
                    logger.warning(f"[BASKET] klines {sym} failed: {e}")
                    raw = []
            return sym, [float(c["close"]) for c in closed_candles(raw or [], INTERVAL_MS["D"], now_ms)]

        got = await asyncio.gather(*[one(s) for s in symbols])
        return {s: c for s, c in got if c}

    async def _prices(self, symbols: List[str]) -> Dict[str, float]:
        sem = asyncio.Semaphore(CONCURRENCY)

        async def one(sym):
            async with sem:
                try:
                    t = await self.engine._market.get_ticker(sym)
                    return sym, float(t["lastPrice"]) if t and t.get("lastPrice") else None
                except Exception as e:
                    logger.warning(f"[BASKET] ticker {sym} failed: {e}")
                    return sym, None

        got = await asyncio.gather(*[one(s) for s in set(symbols)])
        return {s: p for s, p in got if p}

    async def _open(self, sym: str, side: str, usdt: float, price: Optional[float]) -> bool:
        if not price:
            logger.error(f"[BASKET] bot={self.bot.id} no price for {sym} — leg skipped")
            return False
        res = await self.engine._executor.open_position(
            symbol=sym, side=side.lower(), order_volume_usdt=usdt,
            leverage=self.bot.config.get("leverage", 2), sl_percent=None, tp_percent=None)
        if not res or not res.get("success"):
            logger.error(f"[BASKET] bot={self.bot.id} open {sym} {side} failed: {res and res.get('error')}")
            return False
        pos = Position(bot_id=self.bot.id, symbol=sym, side=side, total_size=usdt, average_price=price,
                       order_count=1, current_sl=0.0, is_open=True, is_bot_managed=True, trailing_enabled=False)
        self.db.add(pos)
        await self.db.flush()
        self.db.add(Order(position_id=pos.id, bot_id=self.bot.id, exchange_order_id=res.get("orderId"),
                          symbol=sym, side=side.lower(), size=usdt, price=price,
                          order_number=1, status="FILLED", filled_at=datetime.utcnow()))
        self.positions[sym] = pos
        return True

    async def _close(self, sym: str, price: float, reason: str) -> float:
        pos = self.positions.get(sym)
        if pos is None:
            return 0.0
        res = await self.engine._executor.close_position(symbol=sym, side=pos.side, quantity=None)
        if not res or not res.get("success"):
            logger.error(f"[BASKET] bot={self.bot.id} close {sym} failed on exchange — closing locally anyway")
        exit_ = price
        fee_rate = getattr(self.engine._executor, "fee_rate", 0.0) or 0.0
        pnl, fees = leg_pnl(pos.side, pos.total_size, pos.average_price, exit_, fee_rate)
        self.db.add(Trade(
            bot_id=self.bot.id, position_id=pos.id, symbol=sym, side=pos.side, entry_price=pos.average_price,
            average_price=pos.average_price, total_size=pos.total_size, exit_price=exit_, exit_reason=reason,
            pnl=pnl, pnl_percent=pnl / pos.total_size * 100 if pos.total_size else 0, fees=fees, total_orders=1,
            opened_at=pos.opened_at or datetime.utcnow(),
        ))
        pos.is_open = False
        pos.closed_at = datetime.utcnow()
        pos.realized_pnl = pnl
        self.positions.pop(sym, None)
        self.bot.total_pnl = (self.bot.total_pnl or 0.0) + pnl
        await self.engine._publisher.publish("position_closed", {
            "bot_id": self.bot.id, "symbol": sym, "side": pos.side, "exit_price": exit_,
            "exit_reason": reason, "pnl": pnl, "total_orders": 1, "entry_price": pos.average_price,
            "average_price": pos.average_price,
        })
        return pnl
