'use client';

import { useState } from 'react';
import type { Capabilities, Side, TerminalOrder, TerminalPosition, TerminalState } from '@/lib/terminal';
import { fmtPrice, fmtUsd } from '@/lib/terminal';

interface Props {
  state: TerminalState | undefined;
  caps: Capabilities;
  onSelectSymbol: (s: string) => void;
  onClose: (p: TerminalPosition, fraction: number) => void;
  onEditStops: (p: TerminalPosition) => void;
  onCloseLimit: (p: TerminalPosition) => void;
  onCancel: (o: TerminalOrder) => void;
}

const sideCls = (s: Side) => (s === 'LONG' ? 'text-[#5fe3bd]' : 'text-[#f47b69]');
const KIND: Record<string, string> = { StopLoss: 'стоп', TakeProfit: 'тейк', PartialStopLoss: 'стоп', PartialTakeProfit: 'тейк',
  TrailingStop: 'трейлинг', Stop: 'условный' };

export default function AccountTabs({ state, caps, onSelectSymbol, onClose, onEditStops, onCloseLimit, onCancel }: Props) {
  const [tab, setTab] = useState<'pos' | 'ord'>('pos');
  const positions = state?.positions ?? [];
  const orders = state?.orders ?? [];
  const th = 'text-left font-normal text-gray-500 px-2 py-1';
  const td = 'px-2 py-1 font-mono whitespace-nowrap';

  return (
    <div className="text-xs">
      <div className="flex gap-4 border-b border-[#1d292f] px-2">
        {([['pos', `Позиции ${positions.length}`], ['ord', `Ордера ${orders.length}`]] as const).map(([k, label]) => (
          <button key={k} onClick={() => setTab(k)}
            className={`py-2 -mb-px border-b-2 ${tab === k ? 'border-[#27ab9c] text-white' : 'border-transparent text-gray-400'}`}>
            {label}
          </button>
        ))}
      </div>
      <div className="overflow-x-auto">
        {tab === 'pos' ? (
          positions.length === 0 ? <div className="p-3 text-gray-500">Открытых позиций нет</div> : (
            <table className="w-full">
              <thead><tr>
                {['Монета', 'Размер', 'Стоимость', 'Вход', 'Mark', 'Ликвидация', 'PnL', 'SL / TP', ''].map(h => <th key={h} className={th}>{h}</th>)}
              </tr></thead>
              <tbody>
                {positions.map(p => (
                  <tr key={`${p.symbol}-${p.side}`} className="border-t border-[#131c20] hover:bg-[#10181c]">
                    <td className={td}>
                      <button className="hover:underline" onClick={() => onSelectSymbol(p.symbol)}>{p.symbol}</button>{' '}
                      <span className={sideCls(p.side)}>{p.side}</span>
                      {p.leverage && <span className="text-gray-500"> {p.leverage}x</span>}
                      {p.bot && <span className="ml-1 px-1 rounded bg-amber-900/40 text-amber-300" title="позицию ведёт бот">бот #{p.bot.bot_id}</span>}
                    </td>
                    <td className={td}>{p.size}</td>
                    <td className={td}>{p.value_usdt.toFixed(2)}</td>
                    <td className={td}>{fmtPrice(p.avg_price)}</td>
                    <td className={td}>{fmtPrice(p.mark_price)}</td>
                    <td className={`${td} text-amber-400`}>{fmtPrice(p.liq_price)}</td>
                    <td className={`${td} ${p.unrealized_pnl >= 0 ? 'text-[#5fe3bd]' : 'text-[#f47b69]'}`}>{fmtUsd(p.unrealized_pnl, true)}</td>
                    <td className={td}>{fmtPrice(p.stop_loss)} / {fmtPrice(p.take_profit)}</td>
                    <td className={`${td} text-right`}>
                      {p.bot ? <span className="text-gray-500">через бота</span> : (
                        <span className="inline-flex gap-1">
                          <button onClick={() => onEditStops(p)} className="px-2 py-0.5 rounded bg-[#152025] hover:bg-[#1c2a30]">SL/TP</button>
                          {caps.limit && <button onClick={() => onCloseLimit(p)} title="закрыть лимитным ордером (только уменьшение позиции)"
                            className="px-2 py-0.5 rounded bg-[#152025] hover:bg-[#1c2a30]">Лимит</button>}
                          {caps.partial_close && <button onClick={() => onClose(p, 0.5)} className="px-2 py-0.5 rounded bg-[#152025] hover:bg-[#1c2a30]">50%</button>}
                          <button onClick={() => onClose(p, 1)} title="закрыть по рынку" className="px-2 py-0.5 rounded bg-[#28161a] text-[#f47b69] hover:bg-[#3a1d22]">По рынку</button>
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )
        ) : (
          orders.length === 0 ? <div className="p-3 text-gray-500">{state?.orders_error ?? 'Активных ордеров нет'}</div> : (
            <table className="w-full">
              <thead><tr>
                {['Монета', 'Тип', 'Цена', 'Количество', 'Исполнено', ''].map(h => <th key={h} className={th}>{h}</th>)}
              </tr></thead>
              <tbody>
                {orders.map(o => (
                  <tr key={o.order_id} className="border-t border-[#131c20] hover:bg-[#10181c]">
                    <td className={td}>
                      <button className="hover:underline" onClick={() => onSelectSymbol(o.symbol)}>{o.symbol}</button>{' '}
                      <span className={sideCls(o.position_side)}>{o.side === 'Buy' ? 'покупка' : 'продажа'}</span>
                    </td>
                    <td className={td}>{o.kind ? KIND[o.kind] ?? o.kind : o.type}{o.reduce_only ? ' · закрытие' : ''}</td>
                    <td className={td}>{fmtPrice(o.trigger_price ?? o.price)}</td>
                    <td className={td}>{o.qty ?? '—'}</td>
                    <td className={td}>{o.filled_qty ?? 0}</td>
                    <td className={`${td} text-right`}>
                      {o.kind ? <span className="text-gray-500">SL/TP позиции</span> : !caps.cancel ? <span className="text-gray-500">—</span> : (
                        <button onClick={() => onCancel(o)} className="px-2 py-0.5 rounded bg-[#152025] hover:bg-[#1c2a30]">Отменить</button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )
        )}
      </div>
    </div>
  );
}
