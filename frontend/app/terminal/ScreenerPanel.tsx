'use client';

import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { apiError, terminalApi, type ScreenerRow } from '@/lib/terminal';

type SortKey = 'avg_candle_pct' | 'vol_1h_pct' | 'change_24h_pct' | 'range_pct';

const REGIME: Record<string, { label: string; cls: string; hint: string }> = {
  PUMPING: { label: 'памп', cls: 'bg-[#0c2523] text-[#5fe3bd]', hint: 'объём часа ≥15% дня, цена у хая дня — лонг вдогонку опасен' },
  DUMPING: { label: 'слив', cls: 'bg-[#28161a] text-[#f47b69]', hint: 'объём часа ≥15% дня, цена у лоя дня — смотреть шорт' },
  TURNING: { label: 'разворот', cls: 'bg-[#2a2410] text-amber-300', hint: 'объём часа ≥15% дня, цена в середине диапазона — ждать направления' },
  COOLING: { label: 'остывает', cls: 'text-gray-500', hint: 'объём часа <5% дня — интерес ушёл' },
};

const COLS: { k: SortKey; l: string; t: string }[] = [
  { k: 'avg_candle_pct', l: 'Свеча', t: 'средний размер минутной свечи за 20 минут, %' },
  { k: 'vol_1h_pct', l: 'Час', t: 'доля оборота дня за последний закрытый час, %. Норма ≈4%, горячо ≥15%' },
  { k: 'range_pct', l: 'Диап.', t: 'где цена в дневном диапазоне: 0% — на лоу, 100% — на хае' },
  { k: 'change_24h_pct', l: '24ч', t: 'изменение цены за 24 часа, %' },
];

/** Скринер: волатильные монеты из топ-50 Bybit по обороту. Клик — открыть монету на графике.
 *  compact — узкая колонка (монета, режим и одна метрика — та, по которой сортировка), чтобы не отнимать ширину у графика. */
export default function ScreenerPanel({ symbol, onSelect, compact, onToggleCompact }: {
  symbol: string; onSelect: (s: string) => void; compact: boolean; onToggleCompact: () => void;
}) {
  const [onlyVolatile, setOnlyVolatile] = useState(true);
  const [sort, setSort] = useState<SortKey>('avg_candle_pct');
  const q = useQuery({
    queryKey: ['terminal-screener'],
    queryFn: async () => (await terminalApi.screener()).data,
    // сервер отдаёт прошлый скан сразу и считает свежий в фоне — тогда заглянуть снова через 10 с
    refetchInterval: query => (query.state.data?.refreshing ? 10_000 : 60_000), refetchOnWindowFocus: false, retry: 1,
  });
  const rows = useMemo(() => {
    const list = (q.data?.rows ?? []).filter(r => !onlyVolatile || r.volatile);
    const v = (r: ScreenerRow) => (sort === 'change_24h_pct' ? Math.abs(r[sort] ?? 0) : r[sort] ?? -1);
    return [...list].sort((a, b) => v(b) - v(a));
  }, [q.data, onlyVolatile, sort]);

  const num = (x: number | null, d = 1) => (x == null ? '—' : x.toFixed(d));
  const cols = compact ? COLS.filter(c => c.k === sort) : COLS;
  return (
    <div className="flex flex-col h-full text-xs">
      <div className="flex items-center gap-2 px-2 py-1.5 border-b border-[#1d292f]">
        {!compact && <span className="font-semibold text-gray-300">Скринер</span>}
        <label className="flex items-center gap-1 text-gray-400 cursor-pointer" title="только волатильные: средняя минутная свеча от 0.5%">
          <input type="checkbox" checked={onlyVolatile} onChange={e => setOnlyVolatile(e.target.checked)} />
          {compact ? 'волат.' : 'волатильные'}
        </label>
        {compact && (
          <select value={sort} onChange={e => setSort(e.target.value as SortKey)} title="метрика и сортировка"
            className="bg-[#0b1013] border border-[#1d292f] rounded text-gray-300 px-0.5">
            {COLS.map(c => <option key={c.k} value={c.k}>{c.l}</option>)}
          </select>
        )}
        <span className="ml-auto text-gray-500">
          {q.isFetching ? '…' : !compact && q.data?.scanned_at_ms ? new Date(q.data.scanned_at_ms).toLocaleTimeString().slice(0, 5) : ''}
        </span>
        <button onClick={onToggleCompact} title={compact ? 'развернуть: все колонки' : 'свернуть в узкую колонку — шире график'}
          className="hidden lg:block text-gray-400 hover:text-white px-1">{compact ? '»' : '«'}</button>
      </div>
      {q.error ? <div className="p-2 text-red-400">{apiError(q.error)}</div>
        : !q.data ? <div className="p-2 text-gray-500">Сканирую топ-50…</div>
        : rows.length === 0 ? <div className="p-2 text-gray-500">Волатильных монет сейчас нет — снимите галочку, чтобы видеть весь топ-50</div> : (
          <div className="overflow-y-auto flex-1">
            <table className="w-full font-mono">
              <thead className="sticky top-0 bg-[#0b1013]">
                <tr className="text-gray-500">
                  <th className="text-left font-normal px-2 py-1">Монета</th>
                  {cols.map(c => (
                    <th key={c.k} title={c.t} onClick={() => setSort(c.k)}
                      className={`text-right font-normal px-1 py-1 cursor-pointer ${sort === c.k ? 'text-white' : ''}`}>{c.l}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map(r => {
                  const reg = r.regime ? REGIME[r.regime] : null;
                  return (
                    <tr key={r.symbol} onClick={() => onSelect(r.symbol)}
                      className={`cursor-pointer border-t border-[#131c20] hover:bg-[#10181c] ${r.symbol === symbol ? 'bg-[#1c2a30]' : ''}`}>
                      <td className="px-2 py-1">
                        <div>{r.symbol.replace(/USDT$/, '')}</div>
                        {reg && <span title={reg.hint} className={`px-1 rounded text-[10px] ${reg.cls}`}>{reg.label}</span>}
                      </td>
                      {cols.map(c => <Cell key={c.k} k={c.k} r={r} num={num} />)}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
    </div>
  );
}

function Cell({ k, r, num }: { k: SortKey; r: ScreenerRow; num: (x: number | null, d?: number) => string }) {
  if (k === 'avg_candle_pct')
    return <td className={`text-right px-1 ${r.avg_candle_pct >= 1.5 ? 'text-amber-300' : ''}`}>{num(r.avg_candle_pct, 2)}</td>;
  if (k === 'vol_1h_pct')
    return <td className={`text-right px-1 ${(r.vol_1h_pct ?? 0) >= 15 ? 'text-amber-300' : (r.vol_1h_pct ?? 99) < 5 ? 'text-gray-500' : ''}`}>{num(r.vol_1h_pct)}</td>;
  if (k === 'range_pct')
    return <td className={`text-right px-1 ${(r.range_pct ?? 50) >= 80 ? 'text-[#5fe3bd]' : (r.range_pct ?? 50) <= 20 ? 'text-[#f47b69]' : ''}`}>{num(r.range_pct, 0)}</td>;
  return <td className={`text-right px-1 ${r.change_24h_pct >= 0 ? 'text-[#5fe3bd]' : 'text-[#f47b69]'}`}>{num(r.change_24h_pct)}</td>;
}
