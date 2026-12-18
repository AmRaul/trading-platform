import type { Bot, BasketLeg } from '@/lib/types';

const money = (n: number) => `${n >= 0 ? '+' : ''}$${n.toFixed(2)}`;
const tone = (n: number) => (n >= 0 ? 'text-green-400' : 'text-red-400');

function when(ms?: number | null) {
  if (!ms) return '—';
  const h = Math.round((ms - Date.now()) / 3_600_000);
  if (h <= 0) return 'сейчас';
  return h >= 48 ? `через ${Math.round(h / 24)} дн` : `через ${h} ч`;
}

function Leg({ leg }: { leg: BasketLeg }) {
  return (
    <div className="flex justify-between">
      <span className={leg.side === 'LONG' ? 'text-green-300' : 'text-red-300'}>{leg.symbol.replace('USDT', '')}</span>
      {leg.unrealized_pnl != null
        ? <span className={tone(leg.unrealized_pnl)}>{money(leg.unrealized_pnl)}</span>
        : <span className="text-gray-600">—</span>}
    </div>
  );
}

/** Корзина «моментум между монетами»: ноги с PnL, следующая ребалансировка (services/basket_runner.py). */
export default function BasketPanel({ bot }: { bot: Bot }) {
  const st = bot.basket;
  if (!st) return null;
  const legs = st.legs ?? [];
  const longs = legs.filter((l) => l.side === 'LONG');
  const shorts = legs.filter((l) => l.side === 'SHORT');
  const unreal = st.unrealized_pnl ?? 0;
  const lookback = bot.config.basket?.lookback_days ?? 28;

  return (
    <div className="pt-2 border-t border-gray-700 mb-1 text-xs">
      {st.rebalances ? (
        <>
          <div className="flex justify-between mb-1">
            <span className="text-gray-500">Открытые ноги</span>
            <span className={`font-semibold ${tone(unreal)}`}>{money(unreal)}</span>
          </div>
          {legs.length ? (
            <div className="grid grid-cols-2 gap-x-3 mb-1">
              <div><div className="text-gray-500 mb-0.5">Лонг · сильные</div>{longs.map((l) => <Leg key={l.symbol} leg={l} />)}</div>
              <div><div className="text-gray-500 mb-0.5">Шорт · слабые</div>{shorts.map((l) => <Leg key={l.symbol} leg={l} />)}</div>
            </div>
          ) : (
            <div className="text-gray-500 mb-1">
              Лонг: {(st.longs ?? []).map((s) => s.replace('USDT', '')).join(', ') || '—'} · Шорт: {(st.shorts ?? []).map((s) => s.replace('USDT', '')).join(', ') || '—'}
            </div>
          )}
          <div className="flex justify-between text-gray-500">
            <span>Рейтинг за {lookback} дн · ребалансировок {st.rebalances}</span>
            <span>следующая {when(st.next_rebalance_ms)}</span>
          </div>
        </>
      ) : (
        <div className="text-purple-300">Корзина собирается — первая ребалансировка в ближайшую минуту</div>
      )}
      {st.last_error && <div className="text-yellow-400 mt-1">{st.last_error}</div>}
      {!!st.failed_opens?.length && <div className="text-red-400 mt-1">Не открылись: {st.failed_opens.join(', ')}</div>}
    </div>
  );
}
