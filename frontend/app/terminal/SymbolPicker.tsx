'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronDown, Search, Star } from 'lucide-react';
import { apiError, fmtPrice, terminalApi, type SymbolRow } from '@/lib/terminal';

type Src = 'bybit' | 'bitget';
const SRC_NAME: Record<Src, string> = { bybit: 'Bybit', bitget: 'Bitget' };

/** Избранное — одно на все биржи (по названию монеты), хранится на сервере: одинаково на компьютере и телефоне */
export function useFavorites() {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ['terminal-favorites'],
    queryFn: async () => (await terminalApi.favorites()).data.symbols,
    staleTime: Infinity,
  });
  const m = useMutation({
    mutationFn: async (next: string[]) => (await terminalApi.saveFavorites(next)).data.symbols,
    onMutate: async next => {
      await qc.cancelQueries({ queryKey: ['terminal-favorites'] });
      const prev = qc.getQueryData<string[]>(['terminal-favorites']);
      qc.setQueryData(['terminal-favorites'], next);   // звезда загорается сразу
      return { prev };
    },
    onError: (_e, _n, ctx) => qc.setQueryData(['terminal-favorites'], ctx?.prev),
    onSuccess: saved => qc.setQueryData(['terminal-favorites'], saved),
  });
  const list = q.data ?? [];
  const toggle = (s: string) => m.mutate(list.includes(s) ? list.filter(x => x !== s) : [...list, s]);
  return { favorites: list, loaded: q.isSuccess, toggle };
}

/** Монеты выбранной биржи: список — для проверки «есть ли монета на бирже», цены обновляются, пока список открыт */
export function useExchangeSymbols(src: Src, live: boolean) {
  return useQuery({
    queryKey: ['terminal-symbols', src],
    queryFn: async () => (await terminalApi.symbols(src)).data,
    staleTime: 30_000,
    refetchInterval: live ? 30_000 : false,
    refetchOnWindowFocus: false,
  });
}

const fmtTurnover = (v: number | null) =>
  v == null ? '—' : v >= 1e9 ? `${(v / 1e9).toFixed(2)}B` : v >= 1e6 ? `${(v / 1e6).toFixed(1)}M` : `${(v / 1e3).toFixed(0)}K`;

type SortKey = 'turnover_24h' | 'change_24h_pct' | 'symbol';

interface Props {
  symbol: string;
  src: Src;
  onSelect: (s: string) => void;
}

/** Кнопка с текущей монетой; по клику — список монет биржи с поиском, сортировкой и избранным (как на Bybit) */
export default function SymbolPicker({ symbol, src, onSelect }: Props) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [tab, setTabState] = useState<'fav' | 'all'>(() =>
    (typeof window !== 'undefined' && localStorage.getItem('terminal-symbol-tab') === 'fav' ? 'fav' : 'all'));
  const setTab = (t: 'fav' | 'all') => { setTabState(t); localStorage.setItem('terminal-symbol-tab', t); };
  const [sort, setSort] = useState<{ k: SortKey; desc: boolean }>({ k: 'turnover_24h', desc: true });
  const box = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const { favorites, toggle } = useFavorites();
  const symbolsQ = useExchangeSymbols(src, open);
  const rows = useMemo(() => symbolsQ.data?.symbols ?? [], [symbolsQ.data]);
  const bySymbol = useMemo(() => new Map(rows.map(r => [r.symbol, r])), [rows]);
  const listed = (s: string) => !symbolsQ.data || bySymbol.has(s);   // пока список не пришёл — не пугаем

  // закрыть кликом мимо и по Esc
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    setTimeout(() => input.current?.focus(), 0);
    return () => { document.removeEventListener('mousedown', onDown); document.removeEventListener('keydown', onKey); };
  }, [open]);

  const shown = useMemo(() => {
    const q = query.trim().toUpperCase().replace(/USDT$/, '');
    const match = (s: string) => !q || s.replace(/USDT$/, '').includes(q);
    if (tab === 'fav') {
      // избранное — в своём порядке; монеты, которых нет на этой бирже, остаются (серыми)
      return favorites.filter(match).map(s => bySymbol.get(s) ?? { symbol: s, base: s.replace(/USDT$/, ''),
        last_price: null, change_24h_pct: null, turnover_24h: null, missing: true as const });
    }
    const list = rows.filter(r => match(r.symbol));
    const v = (r: SymbolRow) => (sort.k === 'symbol' ? r.symbol : r[sort.k] ?? -Infinity);
    // точное совпадение с поиском — первым
    return [...list].sort((a, b) => {
      if (q) {
        const ea = a.base === q ? 1 : 0, eb = b.base === q ? 1 : 0;
        if (ea !== eb) return eb - ea;
      }
      const x = v(a), y = v(b);
      const c = x < y ? -1 : x > y ? 1 : 0;
      return sort.desc ? -c : c;
    });
  }, [tab, favorites, bySymbol, rows, query, sort]);

  const pick = (s: string) => { onSelect(s); setOpen(false); setQuery(''); };
  const head = (k: SortKey, label: string, cls = 'text-right') => (
    <th onClick={() => setSort(p => ({ k, desc: p.k === k ? !p.desc : k !== 'symbol' }))}
      className={`${cls} font-normal px-2 py-1 cursor-pointer select-none ${sort.k === k && tab === 'all' ? 'text-white' : ''}`}>
      {label}{sort.k === k && tab === 'all' ? (sort.desc ? ' ↓' : ' ↑') : ''}
    </th>
  );
  const missingHere = symbolsQ.data && !bySymbol.has(symbol);

  return (
    <div ref={box} className="relative">
      <button onClick={() => setOpen(!open)} title={`монеты ${SRC_NAME[src]}: поиск и избранное`}
        className="flex items-center gap-1.5 bg-[#10181c] border border-[#1d292f] hover:border-[#2c3f47] rounded px-2 py-1 font-mono">
        <Star size={13} className={favorites.includes(symbol) ? 'fill-amber-400 text-amber-400' : 'text-gray-500'} />
        <span className="text-white">{symbol}</span>
        {missingHere && <span className="text-[10px] text-red-400 font-sans">нет на {SRC_NAME[src]}</span>}
        <ChevronDown size={14} className="text-gray-400" />
      </button>

      {open && (
        <div className="absolute z-40 left-0 mt-1 w-[460px] max-w-[95vw] bg-[#0b1013] border border-[#1d292f] rounded shadow-2xl text-xs">
          <div className="flex items-center gap-2 px-2 py-2 border-b border-[#1d292f]">
            <Search size={14} className="text-gray-500" />
            <input ref={input} value={query} onChange={e => setQuery(e.target.value)} placeholder="Поиск монеты"
              onKeyDown={e => { if (e.key === 'Enter' && shown[0] && !('missing' in shown[0])) pick(shown[0].symbol); }}
              className="flex-1 bg-transparent outline-none uppercase placeholder:normal-case text-sm text-white" />
            <span className="text-gray-500">{SRC_NAME[src]} · {rows.length}</span>
          </div>
          <div className="flex gap-1 px-2 pt-1.5 border-b border-[#1d292f]">
            {([['fav', `Избранное ${favorites.length || ''}`], ['all', 'Все USDT-перпы']] as const).map(([k, l]) => (
              <button key={k} onClick={() => setTab(k)}
                className={`px-2 py-1 -mb-px border-b-2 ${tab === k ? 'border-amber-400 text-white' : 'border-transparent text-gray-400 hover:text-white'}`}>{l}</button>
            ))}
            {symbolsQ.data?.stale && <span className="ml-auto self-center text-amber-400" title="биржа не ответила — показан прошлый список">цены устарели</span>}
          </div>
          <div className="max-h-[420px] overflow-y-auto">
            {symbolsQ.error ? <div className="p-3 text-red-400">{apiError(symbolsQ.error)}</div>
              : !symbolsQ.data && tab === 'all' ? <div className="p-3 text-gray-500">Загружаю монеты {SRC_NAME[src]}…</div>
              : shown.length === 0 ? (
                <div className="p-3 text-gray-500">
                  {tab === 'fav' && !query ? 'Избранного пока нет — нажми ★ у монеты во вкладке «Все».' : 'Ничего не найдено'}
                </div>
              ) : (
                <table className="w-full font-mono">
                  <thead className="sticky top-0 bg-[#0b1013] text-gray-500">
                    <tr>
                      <th className="w-6" />
                      {head('symbol', 'Монета', 'text-left')}
                      <th className="text-right font-normal px-2 py-1">Цена</th>
                      {head('change_24h_pct', '24ч %')}
                      {head('turnover_24h', 'Оборот')}
                    </tr>
                  </thead>
                  <tbody>
                    {shown.map(r => {
                      const missing = 'missing' in r || !listed(r.symbol);
                      const fav = favorites.includes(r.symbol);
                      return (
                        <tr key={r.symbol} onClick={() => !missing && pick(r.symbol)}
                          title={missing ? `${r.symbol} нет на ${SRC_NAME[src]}` : undefined}
                          className={`border-t border-[#131c20] ${missing ? 'text-gray-600 cursor-not-allowed'
                            : 'cursor-pointer hover:bg-[#10181c]'} ${r.symbol === symbol ? 'bg-[#1c2a30]' : ''}`}>
                          <td className="pl-2">
                            <button onClick={e => { e.stopPropagation(); toggle(r.symbol); }}
                              title={fav ? 'убрать из избранного' : 'в избранное'} className="align-middle">
                              <Star size={13} className={fav ? 'fill-amber-400 text-amber-400' : 'text-gray-600 hover:text-gray-300'} />
                            </button>
                          </td>
                          <td className="px-2 py-1">
                            {r.base}<span className="text-gray-600">USDT</span>
                            {missing && <span className="ml-2 font-sans text-[10px]">нет на {SRC_NAME[src]}</span>}
                          </td>
                          <td className="text-right px-2">{fmtPrice(r.last_price)}</td>
                          <td className={`text-right px-2 ${r.change_24h_pct == null ? '' : r.change_24h_pct >= 0 ? 'text-[#5fe3bd]' : 'text-[#f47b69]'}`}>
                            {r.change_24h_pct == null ? '—' : `${r.change_24h_pct >= 0 ? '+' : ''}${r.change_24h_pct.toFixed(2)}`}
                          </td>
                          <td className="text-right px-2 text-gray-400">{fmtTurnover(r.turnover_24h)}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              )}
          </div>
        </div>
      )}
    </div>
  );
}
