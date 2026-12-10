'use client';

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { useQuery } from '@tanstack/react-query';
import { RefreshCw } from 'lucide-react';
import Navbar from '@/components/Navbar';
import { botsApi, chartApi } from '@/lib/api';
import type { Bot } from '@/lib/types';
import BotsChartView, { BOT_COLORS, LINE_COLORS, eventsByBar, exitLabel, tfSeconds, type BarEvent } from './BotsChartView';

const TIMEFRAMES = [
  { v: '', label: 'как у бота' }, { v: '1', label: '1m' }, { v: '5', label: '5m' }, { v: '15', label: '15m' },
  { v: '60', label: '1h' }, { v: '240', label: '4h' }, { v: 'D', label: '1D' },
];
const PERIODS = [
  { h: 6, label: '6 ч' }, { h: 24, label: '1 д' }, { h: 72, label: '3 д' }, { h: 168, label: '7 д' },
  { h: 720, label: '30 д' }, { h: 2160, label: '90 д' },
];
const EXCHANGE_LABEL: Record<string, string> = { paper: 'бумага', cryptorg: 'Cryptorg', bybit: 'Bybit', bitget: 'Bitget' };

const fmtTime = (t: number) => new Date(t * 1000).toISOString().slice(0, 16).replace('T', ' ');

function ChartPage() {
  const router = useRouter();
  const params = useSearchParams();
  const botParam = params.get('bot');

  const { data: bots = [] } = useQuery({
    queryKey: ['bots'],
    queryFn: async () => (await botsApi.getAll()).data,
  });

  const [symbol, setSymbol] = useState<string>(params.get('symbol')?.toUpperCase() ?? '');
  const [selected, setSelected] = useState<number[]>(botParam ? [Number(botParam)] : []);
  const [timeframe, setTimeframe] = useState('');
  const [hours, setHours] = useState(72);
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [hoverBar, setHoverBar] = useState<number | null>(null);
  const [focus, setFocus] = useState<{ from: number; to: number } | null>(null);

  // ?bot=ID — монета этого бота; остальные боты по монете можно включить галочками
  useEffect(() => {
    if (!symbol && botParam && bots.length) {
      const b = bots.find((x: Bot) => x.id === Number(botParam));
      if (b) setSymbol(b.symbol);
    }
  }, [bots, botParam, symbol]);

  const symbols = useMemo(() => Array.from(new Set(bots.map((b: Bot) => b.symbol))).sort(), [bots]);
  const symbolBots = useMemo(() => bots.filter((b: Bot) => b.symbol === symbol), [bots, symbol]);

  // по умолчанию — все боты монеты (если не пришли с конкретным ботом); один раз на монету,
  // чтобы снятые вручную галочки не возвращались
  const defaultedFor = useRef<string>('');
  useEffect(() => {
    if (!symbol || !symbolBots.length || defaultedFor.current === symbol) return;
    defaultedFor.current = symbol;
    if (!selected.length && !botParam) setSelected(symbolBots.map((b: Bot) => b.id));
  }, [symbol, symbolBots, selected.length, botParam]);

  const ids = selected.filter(id => symbolBots.some((b: Bot) => b.id === id));
  const { data, error, isFetching, refetch } = useQuery({
    queryKey: ['bots-chart', symbol, ids.join(','), timeframe, hours],
    queryFn: async () => (await chartApi.get({
      bot_ids: ids.join(','), timeframe: timeframe || undefined, hours,
    })).data,
    enabled: ids.length > 0,
    refetchInterval: autoRefresh ? 60_000 : false,
    refetchOnWindowFocus: false,
  });

  const colorOf = useMemo(() => {
    const order = new Map<number, number>();
    symbolBots.forEach((b: Bot, i: number) => order.set(b.id, i));
    return (id: number) => BOT_COLORS[(order.get(id) ?? 0) % BOT_COLORS.length];
  }, [symbolBots]);
  const nameOf = useMemo(() => {
    const m = new Map<number, string>(bots.map((b: Bot) => [b.id, `#${b.id} ${b.side}`]));
    return (id: number) => m.get(id) ?? `#${id}`;
  }, [bots]);
  const colorCb = useCallback(colorOf, [colorOf]);
  const nameCb = useCallback(nameOf, [nameOf]);

  const events = useMemo(() => (data ? eventsByBar(data, colorOf, nameOf) : new Map<number, BarEvent[]>()), [data, colorOf, nameOf]);
  const hoverEvents = hoverBar !== null ? events.get(hoverBar) ?? [] : [];
  const hoverCandle = hoverBar !== null ? data?.candles.find(c => c.time === hoverBar) : undefined;

  const setSym = (s: string) => {
    setSymbol(s);
    setSelected([]);
    router.replace(`/chart?symbol=${s}`);
  };
  const toggle = (id: number) => setSelected(sel => (sel.includes(id) ? sel.filter(x => x !== id) : [...sel, id]));

  const lines = useMemo(() => {
    const seen = new Map<string, string>();
    for (const b of data?.bots ?? []) for (const l of b.overlay?.lines ?? []) seen.set(l.id, l.name);
    return Array.from(seen.entries());
  }, [data]);

  const errText = (error as { response?: { data?: { detail?: string } } } | null)?.response?.data?.detail;

  return (
    <div className="min-h-screen bg-gray-900">
      <Navbar />
      <div className="max-w-[1600px] mx-auto px-4 py-6 space-y-4">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-bold mr-2">Bot Chart</h1>
          <select value={symbol} onChange={e => setSym(e.target.value)}
                  className="bg-gray-800 border border-gray-700 rounded px-2 py-1 text-sm">
            <option value="">монета…</option>
            {symbols.map(s => <option key={s} value={s}>{s}</option>)}
          </select>
          <div className="flex rounded overflow-hidden border border-gray-700">
            {TIMEFRAMES.map(t => (
              <button key={t.v} onClick={() => setTimeframe(t.v)}
                      className={`px-2 py-1 text-xs ${timeframe === t.v ? 'bg-sky-700 text-white' : 'bg-gray-800 text-gray-300 hover:bg-gray-700'}`}>
                {t.label}
              </button>
            ))}
          </div>
          <div className="flex rounded overflow-hidden border border-gray-700">
            {PERIODS.map(p => (
              <button key={p.h} onClick={() => setHours(p.h)}
                      className={`px-2 py-1 text-xs ${hours === p.h ? 'bg-sky-700 text-white' : 'bg-gray-800 text-gray-300 hover:bg-gray-700'}`}>
                {p.label}
              </button>
            ))}
          </div>
          <button onClick={() => refetch()} className="flex items-center gap-1 px-2 py-1 text-xs bg-gray-800 border border-gray-700 rounded hover:bg-gray-700">
            <RefreshCw size={12} className={isFetching ? 'animate-spin' : ''} /> обновить
          </button>
          <label className="flex items-center gap-1 text-xs text-gray-400">
            <input type="checkbox" checked={autoRefresh} onChange={e => setAutoRefresh(e.target.checked)} />
            раз в минуту
          </label>
          {data && <span className="text-xs text-gray-500">ТФ {data.timeframe === 'D' ? '1D' : `${data.timeframe}m`}, время UTC, свечи Bybit</span>}
        </div>

        {symbol && (
          <div className="flex flex-wrap gap-2">
            {symbolBots.map((b: Bot) => {
              const info = data?.bots.find(x => x.id === b.id);
              return (
                <label key={b.id} className={`flex items-center gap-2 px-2 py-1 rounded border text-xs cursor-pointer ${
                  selected.includes(b.id) ? 'border-gray-500 bg-gray-800' : 'border-gray-800 bg-gray-900 text-gray-500'}`}>
                  <input type="checkbox" checked={selected.includes(b.id)} onChange={() => toggle(b.id)} />
                  <span className="w-2.5 h-2.5 rounded-full" style={{ background: colorOf(b.id) }} />
                  <span>#{b.id} {b.side} · {EXCHANGE_LABEL[b.exchange] ?? b.exchange}</span>
                  <span className="text-gray-400 max-w-[260px] truncate" title={b.name}>{b.name}</span>
                  {info?.overlay_note && <span className="text-amber-400">({info.overlay_note})</span>}
                </label>
              );
            })}
          </div>
        )}

        {!symbol && <p className="text-gray-400">Выберите монету или откройте график из карточки бота.</p>}
        {symbol && symbolBots.length > 0 && ids.length === 0 && <p className="text-gray-400">Отметьте хотя бы одного бота.</p>}
        {errText && <p className="text-red-400 text-sm">{errText}</p>}

        {data && (
          <>
            <BotsChartView data={data} botColor={colorCb} botName={nameCb} onHover={setHoverBar} focus={focus} />

            <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-gray-400">
              {lines.map(([id, name]) => <span key={id}><span style={{ color: LINE_COLORS[id] ?? '#9ca3af' }}>━</span> {name}</span>)}
              <span><span className="text-yellow-400">● S</span> сигнал входа бота (по закрытию бара)</span>
              <span><span className="text-yellow-400">● X</span> сигнал выхода</span>
              <span>▲▼ #N ордер бота по цене исполнения</span>
              <span>■ выход сделки</span>
              <span>- - средняя и стоп открытой позиции</span>
              <span>··· #N где сработает следующий ордер (добор или страховочный) и его сумма</span>
            </div>

            <div className="bg-gray-800 border border-gray-700 rounded p-3 text-sm min-h-[64px]">
              {hoverBar === null ? (
                <span className="text-gray-500">Наведите на бар — здесь будут сигналы, ордера и выходы на нём.</span>
              ) : (
                <>
                  <div className="text-gray-400 text-xs mb-1">
                    {fmtTime(hoverBar)} UTC
                    {hoverCandle && ` · O ${hoverCandle.open} H ${hoverCandle.high} L ${hoverCandle.low} C ${hoverCandle.close}`}
                  </div>
                  {hoverEvents.length === 0
                    ? <span className="text-gray-500">событий на баре нет</span>
                    : hoverEvents.sort((a, b) => a.time - b.time).map((e, i) => (
                      <div key={i} style={{ color: e.color }}>{e.text}</div>
                    ))}
                </>
              )}
            </div>

            {data.exits.length > 0 && (
              <div className="bg-gray-800 border border-gray-700 rounded overflow-x-auto">
                <table className="w-full text-xs">
                  <thead className="text-gray-400">
                    <tr className="border-b border-gray-700">
                      <th className="text-left p-2">Бот</th><th className="text-left p-2">Открыта</th>
                      <th className="text-left p-2">Закрыта</th><th className="text-right p-2">Средняя</th>
                      <th className="text-right p-2">Выход</th><th className="text-left p-2">Причина</th>
                      <th className="text-right p-2">Ордеров</th><th className="text-right p-2">PnL</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.exits.map(x => (
                      <tr key={`${x.bot_id}-${x.position_id}`} className="border-b border-gray-700/50 hover:bg-gray-700/40 cursor-pointer"
                          onClick={() => {
                            const pad = tfSeconds(data.timeframe) * 30;
                            setFocus({ from: (x.opened_at ?? x.time) - pad, to: x.time + pad });
                          }}>
                        <td className="p-2" style={{ color: colorOf(x.bot_id) }}>{nameOf(x.bot_id)}</td>
                        <td className="p-2">{x.opened_at ? fmtTime(x.opened_at) : '—'}</td>
                        <td className="p-2">{fmtTime(x.time)}</td>
                        <td className="p-2 text-right">{x.average_price}</td>
                        <td className="p-2 text-right">{x.price}</td>
                        <td className="p-2">{exitLabel(x.reason)}</td>
                        <td className="p-2 text-right">{x.total_orders}</td>
                        <td className={`p-2 text-right ${x.pnl >= 0 ? 'text-green-400' : 'text-red-400'}`}>
                          {x.pnl >= 0 ? '+' : ''}{x.pnl.toFixed(2)} $ ({x.pnl_percent.toFixed(2)}%)
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <p className="text-gray-500 text-xs p-2">Клик по сделке — показать её на графике.</p>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  );
}

export default function Page() {
  return (
    <Suspense>
      <ChartPage />
    </Suspense>
  );
}
