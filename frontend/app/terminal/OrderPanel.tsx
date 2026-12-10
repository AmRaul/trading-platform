'use client';

import { useEffect, useMemo, useState } from 'react';
import type { OrderPayload, Side } from '@/lib/terminal';
import { fmtPrice } from '@/lib/terminal';

interface Props {
  symbol: string;
  lastPrice: number | null;
  available: number | null;
  pickedPrice: { price: number; n: number } | null;
  allowLimit: boolean;
  blockedSides: Side[];          // стороны, которые ведёт бот — ордер не пройдёт
  disabled: boolean;
  onSubmit: (o: Omit<OrderPayload, 'client_id'>) => void;
  /** предпросмотр уровней ордера на графике */
  onPreview: (p: { price: number | null; sl: number | null; tp: number | null } | null) => void;
}

const num = (s: string) => {
  const v = Number(s.replace(',', '.'));
  return s.trim() && isFinite(v) && v > 0 ? v : null;
};

export default function OrderPanel({ symbol, lastPrice, available, pickedPrice, allowLimit, blockedSides, disabled, onSubmit, onPreview }: Props) {
  const [type, setType] = useState<'market' | 'limit'>('market');
  const [price, setPrice] = useState('');
  const [amount, setAmount] = useState('100');
  const [leverage, setLeverage] = useState(3);
  const [sl, setSl] = useState('');
  const [tp, setTp] = useState('');
  const [stopsIn, setStopsIn] = useState<'price' | 'pct'>('price');

  // Shift+клик по графику: цена в лимит; если ордер по рынку — переключаем на лимит
  useEffect(() => { if (!allowLimit) setType('market'); }, [allowLimit]);
  useEffect(() => {
    if (!pickedPrice || !allowLimit) return;
    setType('limit');
    setPrice(fmtPrice(pickedPrice.price));
  }, [pickedPrice]);  // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { setPrice(''); setSl(''); setTp(''); }, [symbol]);

  const entry = type === 'limit' ? num(price) : lastPrice;
  const amt = num(amount);

  const levels = (side: Side) => {
    if (!entry) return { sl: null, tp: null };
    const dir = side === 'LONG' ? 1 : -1;
    const conv = (s: string, isSl: boolean) => {
      const v = num(s);
      if (v === null) return null;
      if (stopsIn === 'price') return v;
      return entry * (1 + (isSl ? -1 : 1) * dir * v / 100);
    };
    return { sl: conv(sl, true), tp: conv(tp, false) };
  };

  // предпросмотр — для лонга (для шорта уровни зеркальны, показываем при наведении на кнопку)
  const [hoverSide, setHoverSide] = useState<Side | null>(null);
  useEffect(() => {
    const side = hoverSide ?? 'LONG';
    const l = levels(side);
    if (type === 'limit' || l.sl || l.tp) onPreview({ price: type === 'limit' ? entry : null, sl: l.sl, tp: l.tp });
    else onPreview(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [type, price, sl, tp, stopsIn, hoverSide, lastPrice]);

  const info = (side: Side) => {
    const l = levels(side);
    const margin = amt ? amt / leverage : null;
    const risk = amt && entry && l.sl ? amt * Math.abs(entry - l.sl) / entry : null;
    const reward = amt && entry && l.tp ? amt * Math.abs(l.tp - entry) / entry : null;
    return { ...l, margin, risk, reward };
  };

  const pctBtn = (p: number) => {
    if (!available) return;
    setAmount(String(Math.floor(available * leverage * p * 0.98)));  // 2% запас на комиссию
  };

  const submit = (side: Side) => {
    if (!amt || (type === 'limit' && !num(price))) return;
    const l = levels(side);
    onSubmit({
      symbol, side, order_type: type, amount_usdt: amt, leverage,
      price: type === 'limit' ? num(price)! : undefined,
      stop_loss: l.sl ?? undefined, take_profit: l.tp ?? undefined,
    });
  };

  const long = useMemo(() => info('LONG'), [amt, entry, leverage, sl, tp, stopsIn]);  // eslint-disable-line react-hooks/exhaustive-deps
  const field = 'w-full bg-[#10181c] border border-[#1d292f] rounded px-2 py-1.5 text-sm text-gray-100 font-mono focus:border-[#27ab9c] outline-none';

  return (
    <div className="flex flex-col gap-3 text-sm">
      <div className="grid grid-cols-2 gap-1 bg-[#10181c] rounded p-1">
        {(['market', 'limit'] as const).map(t => (
          <button key={t} onClick={() => setType(t)} disabled={t === 'limit' && !allowLimit}
            title={t === 'limit' && !allowLimit ? 'площадка не принимает лимитные ордера' : undefined}
            className={`py-1 rounded disabled:opacity-30 ${type === t ? 'bg-[#1c2a30] text-white' : 'text-gray-400'}`}>
            {t === 'market' ? 'По рынку' : 'Лимит'}
          </button>
        ))}
      </div>

      {type === 'limit' && (
        <label className="flex flex-col gap-1">
          <span className="text-gray-400 text-xs">Цена · двойной клик по графику</span>
          <input className={field} value={price} onChange={e => setPrice(e.target.value)} placeholder={fmtPrice(lastPrice)} />
        </label>
      )}

      <label className="flex flex-col gap-1">
        <span className="text-gray-400 text-xs flex justify-between">
          <span>Размер позиции, USDT</span>
          <span>свободно {available !== null ? available.toFixed(2) : '—'}</span>
        </span>
        <input className={field} value={amount} onChange={e => setAmount(e.target.value)} />
        <div className="grid grid-cols-4 gap-1">
          {[0.1, 0.25, 0.5, 1].map(p => (
            <button key={p} onClick={() => pctBtn(p)} disabled={!available}
              className="text-xs py-0.5 rounded bg-[#10181c] text-gray-400 hover:text-white disabled:opacity-40">
              {p * 100}%
            </button>
          ))}
        </div>
      </label>

      <label className="flex flex-col gap-1">
        <span className="text-gray-400 text-xs flex justify-between"><span>Плечо</span><span className="font-mono text-gray-200">{leverage}x</span></span>
        <input type="range" min={1} max={20} value={leverage} onChange={e => setLeverage(Number(e.target.value))} className="accent-[#27ab9c]" />
      </label>

      <div className="flex flex-col gap-1">
        <div className="flex justify-between text-xs text-gray-400">
          <span>Стоп и тейк</span>
          <button className="underline" onClick={() => { setStopsIn(stopsIn === 'price' ? 'pct' : 'price'); setSl(''); setTp(''); }}>
            {stopsIn === 'price' ? 'ценой' : 'в % от входа'}
          </button>
        </div>
        <div className="grid grid-cols-2 gap-2">
          <input className={field} value={sl} onChange={e => setSl(e.target.value)} placeholder={stopsIn === 'price' ? 'SL цена' : 'SL %'} />
          <input className={field} value={tp} onChange={e => setTp(e.target.value)} placeholder={stopsIn === 'price' ? 'TP цена' : 'TP %'} />
        </div>
      </div>

      <div className="text-xs text-gray-400 font-mono space-y-0.5">
        <div className="flex justify-between"><span>Маржа</span><span>{long.margin ? `${long.margin.toFixed(2)} $` : '—'}</span></div>
        <div className="flex justify-between"><span>Риск до стопа</span><span className="text-[#f47b69]">{long.risk ? `−${long.risk.toFixed(2)} $` : '—'}</span></div>
        <div className="flex justify-between"><span>До тейка</span><span className="text-[#5fe3bd]">{long.reward ? `+${long.reward.toFixed(2)} $` : '—'}</span></div>
        {stopsIn === 'pct' && <div className="text-[10px] text-gray-500">в % — для лонга; у шорта стоп и тейк зеркально</div>}
      </div>

      <div className="grid grid-cols-2 gap-2">
        {(['LONG', 'SHORT'] as const).map(side => {
          const blocked = blockedSides.includes(side);
          return (
            <button key={side} disabled={disabled || blocked || !amt}
              onMouseEnter={() => setHoverSide(side)} onMouseLeave={() => setHoverSide(null)}
              onClick={() => submit(side)}
              title={blocked ? 'эту сторону монеты ведёт бот' : undefined}
              className={`py-2.5 rounded font-semibold text-white disabled:opacity-40 ${side === 'LONG' ? 'bg-[#1f8f82] hover:bg-[#27ab9c]' : 'bg-[#c4504a] hover:bg-[#e8615a]'}`}>
              {side === 'LONG' ? 'Long' : 'Short'}
            </button>
          );
        })}
      </div>
      {blockedSides.length > 0 && (
        <div className="text-xs text-amber-400">{blockedSides.join(' и ')} по {symbol} ведёт бот — ручной ордер не пройдёт</div>
      )}
    </div>
  );
}
