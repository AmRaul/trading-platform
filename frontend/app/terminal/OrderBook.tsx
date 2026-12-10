'use client';

import { useMemo } from 'react';
import type { Book } from './useBybitOrderbook';
import { fmtPrice } from '@/lib/terminal';

const ROWS = 14;

const fmtSize = (v: number) => (v >= 1e6 ? `${(v / 1e6).toFixed(2)}M` : v >= 1e3 ? `${(v / 1e3).toFixed(1)}K` : v >= 10 ? v.toFixed(0) : v.toPrecision(3));

/** Стакан: продажи сверху, покупки снизу; полоса — накопленный объём; клик по цене — в лимит. */
export default function OrderBook({ book, onPick }: { book: Book | null; onPick: (price: number) => void }) {
  const view = useMemo(() => {
    if (!book || !book.asks.length || !book.bids.length) return null;
    const asks = book.asks.slice(0, ROWS);
    const bids = book.bids.slice(0, ROWS);
    let c = 0;
    const askCum = asks.map(l => (c += l.size));
    c = 0;
    const bidCum = bids.map(l => (c += l.size));
    const max = Math.max(askCum.at(-1) ?? 0, bidCum.at(-1) ?? 0) || 1;
    const big = Math.max(...asks.map(l => l.size), ...bids.map(l => l.size));
    const mid = (asks[0].price + bids[0].price) / 2;
    const spread = asks[0].price - bids[0].price;
    // перекос: доля покупок в первых 14 уровнях
    const imb = (bidCum.at(-1) ?? 0) / ((bidCum.at(-1) ?? 0) + (askCum.at(-1) ?? 0));
    return { asks, bids, askCum, bidCum, max, big, mid, spread, imb };
  }, [book]);

  if (!view) return <div className="p-3 text-xs text-gray-500">Стакан загружается…</div>;

  const row = (price: number, size: number, cum: number, side: 'ask' | 'bid', key: string) => (
    <button key={key} onClick={() => onPick(price)}
      className="relative w-full grid grid-cols-3 px-2 py-[1px] text-[11px] font-mono hover:bg-[#152025] text-right">
      <span className="absolute inset-y-0 right-0" style={{
        width: `${(cum / view.max) * 100}%`, background: side === 'ask' ? 'rgba(232,97,90,.12)' : 'rgba(39,171,156,.12)' }} />
      <span className={`relative text-left ${side === 'ask' ? 'text-[#f47b69]' : 'text-[#5fe3bd]'}`}>{fmtPrice(price)}</span>
      <span className={`relative ${size === view.big ? 'text-[#f2c14e] font-semibold' : 'text-gray-300'}`}>{fmtSize(size)}</span>
      <span className="relative text-gray-500">{fmtSize(cum)}</span>
    </button>
  );

  return (
    <div className="select-none">
      <div className="grid grid-cols-3 px-2 py-1 text-[10px] text-gray-500 text-right">
        <span className="text-left">Цена</span><span>Объём</span><span>Сумма</span>
      </div>
      {[...view.asks].map((l, i) => ({ l, i })).reverse().map(({ l, i }) => row(l.price, l.size, view.askCum[i], 'ask', `a${l.price}`))}
      <div className="flex justify-between px-2 py-1 my-0.5 bg-[#10181c] text-[11px] font-mono">
        <span className="text-white">{fmtPrice(view.mid)}</span>
        <span className="text-gray-500">спред {fmtPrice(view.spread)} ({(view.spread / view.mid * 100).toFixed(3)}%)</span>
      </div>
      {view.bids.map((l, i) => row(l.price, l.size, view.bidCum[i], 'bid', `b${l.price}`))}
      <div className="px-2 pt-1.5">
        <div className="h-1.5 rounded overflow-hidden flex bg-[#28161a]">
          <div className="bg-[#27ab9c]" style={{ width: `${view.imb * 100}%` }} />
        </div>
        <div className="flex justify-between text-[10px] text-gray-500 mt-0.5">
          <span>покупки {(view.imb * 100).toFixed(0)}%</span><span>продажи {((1 - view.imb) * 100).toFixed(0)}%</span>
        </div>
      </div>
    </div>
  );
}
