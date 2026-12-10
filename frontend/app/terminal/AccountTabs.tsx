'use client';

import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import type { AccountRef, Capabilities, JournalRow, Side, TerminalOrder, TerminalPosition, TerminalState } from '@/lib/terminal';
import { apiError, fmtPrice, fmtUsd, terminalHistoryApi } from '@/lib/terminal';

interface Props {
  state: TerminalState | undefined;
  account: AccountRef | null;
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

export default function AccountTabs({ state, account, caps, onSelectSymbol, onClose, onEditStops, onCloseLimit, onCancel }: Props) {
  const [tab, setTab] = useState<'pos' | 'ord' | 'hist' | 'jrn'>('pos');
  const [days, setDays] = useState(7);
  const key = account ? `${account.exchange}:${account.id}` : '';
  const histQ = useQuery({
    queryKey: ['terminal-history', key, days],
    queryFn: async () => (await terminalHistoryApi.history(account!, days)).data,
    enabled: !!account && tab === 'hist', staleTime: 30_000, retry: 1,
  });
  const jrnQ = useQuery({
    queryKey: ['terminal-journal', key],
    queryFn: async () => (await terminalHistoryApi.journal(account!)).data,
    enabled: !!account && tab === 'jrn', refetchInterval: tab === 'jrn' ? 10_000 : false, retry: 1,
  });
  const positions = state?.positions ?? [];
  const orders = state?.orders ?? [];
  const th = 'text-left font-normal text-gray-500 px-2 py-1';
  const td = 'px-2 py-1 font-mono whitespace-nowrap';

  return (
    <div className="text-xs">
      <div className="flex gap-4 border-b border-[#1d292f] px-2">
        {([['pos', `Позиции ${positions.length}`], ['ord', `Ордера ${orders.length}`], ['hist', 'История'], ['jrn', 'Журнал']] as const).map(([k, label]) => (
          <button key={k} onClick={() => setTab(k)}
            className={`py-2 -mb-px border-b-2 ${tab === k ? 'border-[#27ab9c] text-white' : 'border-transparent text-gray-400'}`}>
            {label}
          </button>
        ))}
      </div>
      <div className="overflow-x-auto">
        {tab === 'hist' ? (
          <History q={histQ} days={days} setDays={setDays} onSelectSymbol={onSelectSymbol} th={th} td={td} />
        ) : tab === 'jrn' ? (
          <Journal rows={jrnQ.data} error={jrnQ.error} onSelectSymbol={onSelectSymbol} th={th} td={td} />
        ) : tab === 'pos' ? (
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

type Q<T> = { data?: T; error: unknown; isFetching: boolean };

function History({ q, days, setDays, onSelectSymbol, th, td }: {
  q: Q<import('@/lib/terminal').HistoryResponse>; days: number; setDays: (d: number) => void;
  onSelectSymbol: (s: string) => void; th: string; td: string;
}) {
  const d = q.data;
  return (
    <div>
      <div className="flex items-center gap-3 px-2 py-1.5 text-gray-400">
        {[1, 7, 30, 90].map(n => (
          <button key={n} onClick={() => setDays(n)} className={`px-1.5 rounded ${days === n ? 'bg-[#1c2a30] text-white' : ''}`}>{n} д</button>
        ))}
        {d && (
          <span className="ml-auto font-mono">
            сделок {d.count} · в плюсе {d.count ? Math.round(d.wins / d.count * 100) : 0}% · итог{' '}
            <span className={d.total_pnl >= 0 ? 'text-[#5fe3bd]' : 'text-[#f47b69]'}>{fmtUsd(d.total_pnl, true)} $</span>
          </span>
        )}
      </div>
      {q.error ? <div className="p-3 text-red-400">{apiError(q.error)}</div>
        : !d ? <div className="p-3 text-gray-500">Загрузка…</div>
        : d.closed.length === 0 ? <div className="p-3 text-gray-500">Закрытых сделок за {days} д нет</div> : (
          <table className="w-full">
            <thead><tr>{['Закрыта', 'Монета', 'Кол-во', 'Вход', 'Выход', 'Стоимость', 'PnL'].map(h => <th key={h} className={th}>{h}</th>)}</tr></thead>
            <tbody>
              {d.closed.map((c, i) => (
                <tr key={i} className="border-t border-[#131c20] hover:bg-[#10181c]">
                  <td className={td}>{new Date(c.closed_at_ms).toISOString().slice(5, 16).replace('T', ' ')}</td>
                  <td className={td}>
                    <button className="hover:underline" onClick={() => onSelectSymbol(c.symbol)}>{c.symbol}</button>{' '}
                    <span className={sideCls(c.side)}>{c.side}</span>
                  </td>
                  <td className={td}>{c.qty}</td>
                  <td className={td}>{fmtPrice(c.entry_price)}</td>
                  <td className={td}>{fmtPrice(c.exit_price)}</td>
                  <td className={td}>{c.value_usdt.toFixed(2)}</td>
                  <td className={`${td} ${c.pnl >= 0 ? 'text-[#5fe3bd]' : 'text-[#f47b69]'}`}>{fmtUsd(c.pnl, true)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      <div className="px-2 py-1 text-[10px] text-gray-500">С биржи: все закрытые сделки счёта — и ручные, и ботов. PnL после комиссий биржи, время UTC.</div>
    </div>
  );
}

const ACTION: Record<JournalRow['action'], string> = {
  place: 'ордер', cancel: 'отмена', amend: 'перенос', stops: 'SL/TP', close: 'закрытие',
};

function Journal({ rows, error, onSelectSymbol, th, td }: {
  rows?: JournalRow[]; error: unknown; onSelectSymbol: (s: string) => void; th: string; td: string;
}) {
  if (error) return <div className="p-3 text-red-400">{apiError(error)}</div>;
  if (!rows) return <div className="p-3 text-gray-500">Загрузка…</div>;
  if (!rows.length) return <div className="p-3 text-gray-500">Действий из терминала по этому счёту ещё не было</div>;
  const what = (r: JournalRow) => {
    const parts: string[] = [];
    if (r.action === 'place') {
      parts.push(`${r.order_type === 'limit' ? `лимит ${fmtPrice(r.price)}` : 'по рынку'} · ${r.amount_usdt} USDT · ${r.leverage}x`);
      if (r.stop_loss) parts.push(`SL ${fmtPrice(r.stop_loss)}`);
      if (r.take_profit) parts.push(`TP ${fmtPrice(r.take_profit)}`);
    } else if (r.action === 'close') {
      parts.push(`${r.order_type === 'limit' ? `лимит ${fmtPrice(r.price)}` : 'по рынку'} · ${Math.round((r.fraction ?? 1) * 100)}%`);
    } else if (r.action === 'stops') {
      parts.push(`SL ${r.stop_loss === 0 ? 'снят' : fmtPrice(r.stop_loss)} · TP ${r.take_profit === 0 ? 'снят' : fmtPrice(r.take_profit)}`);
    } else if (r.action === 'amend') {
      parts.push(`новая цена ${fmtPrice(r.price)}`);
    }
    if (r.qty) parts.push(`кол-во ${r.qty}`);
    return parts.join(' · ');
  };
  return (
    <table className="w-full">
      <thead><tr>{['Время', 'Действие', 'Монета', 'Детали', 'Результат'].map(h => <th key={h} className={th}>{h}</th>)}</tr></thead>
      <tbody>
        {rows.map(r => (
          <tr key={r.id} className="border-t border-[#131c20] hover:bg-[#10181c] align-top">
            <td className={td}>{r.time ? r.time.slice(5, 19).replace('T', ' ') : '—'}</td>
            <td className={td}>{ACTION[r.action] ?? r.action}</td>
            <td className={td}>
              {r.symbol ? <button className="hover:underline" onClick={() => onSelectSymbol(r.symbol!)}>{r.symbol}</button> : '—'}{' '}
              {r.side && <span className={sideCls(r.side)}>{r.side}</span>}
            </td>
            <td className={`${td} whitespace-normal`}>{what(r)}</td>
            <td className={`${td} whitespace-normal ${r.success ? 'text-[#5fe3bd]' : 'text-[#f47b69]'}`}>
              {r.success ? 'принято' : r.error ?? 'отказ'}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
