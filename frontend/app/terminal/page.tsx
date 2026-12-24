'use client';

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { wsClient } from '@/lib/websocket';
import Link from 'next/link';
import { Minus, MousePointer2, Plus, Trash2 } from 'lucide-react';
import Navbar from '@/components/Navbar';
import type { AccountRef, Candle, OrderPayload, TerminalOrder, TerminalPosition } from '@/lib/terminal';
import { EXCHANGE_NAME, accountKey, apiError, fmtPrice, fmtUsd, terminalApi, terminalHistoryApi } from '@/lib/terminal';
import TerminalChart, { type ChartLine } from './TerminalChart';
import OrderPanel from './OrderPanel';
import AccountTabs from './AccountTabs';
import TradingViewWidget from './TradingViewWidget';
import { useMarkPrices, withMarks } from './useMarkPrices';
import { useKline } from './useKline';
import { useOrderbook, walls } from './useOrderbook';
import type { MarketSource } from './marketFeeds';
import OrderBook from './OrderBook';
import ScreenerPanel from './ScreenerPanel';
import SymbolPicker, { useExchangeSymbols, useFavorites } from './SymbolPicker';
import CreateBotModal from '../bots/_components/CreateBotModal';

const TIMEFRAMES = [
  { v: '1', l: '1m' }, { v: '5', l: '5m' }, { v: '15', l: '15m' }, { v: '60', l: '1h' },
  { v: '240', l: '4h' }, { v: 'D', l: '1D' },
];
// пока избранного нет — в шапке эти монеты
const QUICK = ['BTCUSDT', 'ETHUSDT', 'SOLUSDT', 'XRPUSDT', 'LINKUSDT', 'AVAXUSDT', 'DOGEUSDT'];
const IND_PRESETS = [
  { k: 'ema:20', l: 'EMA 20' }, { k: 'ema:50', l: 'EMA 50' }, { k: 'ema:200', l: 'EMA 200' },
  { k: 'bb:20:2', l: 'Bollinger' }, { k: 'vwap', l: 'VWAP' }, { k: 'st:10:3', l: 'Supertrend' },
  { k: 'mrc:200', l: 'MRC' }, { k: 'donchian:20', l: 'Donchian 20' }, { k: 'rsi:14', l: 'RSI' }, { k: 'atr:14', l: 'ATR' },
  { k: 'cvd', l: 'CVD' }, { k: 'big', l: 'Крупные сделки' },
];

interface Confirm { title: string; rows: [string, string][]; danger?: boolean; ok: string; resolve: (v: boolean) => void }
interface StopsEdit { p: TerminalPosition; sl: string; tp: string }
interface CloseLimit { p: TerminalPosition; price: string; fraction: number }

const load = <T,>(k: string, d: T): T => {
  if (typeof window === 'undefined') return d;
  try { const v = localStorage.getItem(k); return v ? JSON.parse(v) as T : d; } catch { return d; }
};
const save = (k: string, v: unknown) => localStorage.setItem(k, JSON.stringify(v));
const uid = () => (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`).replace(/-/g, '').slice(0, 32);

function Terminal() {
  const router = useRouter();
  const params = useSearchParams();
  const qc = useQueryClient();

  const [symbol, setSymbol] = useState(params.get('symbol')?.toUpperCase() || 'BTCUSDT');
  const [tf, setTf] = useState(() => load('terminal-tf', '15'));
  const [inds, setInds] = useState<string[]>(() => load('terminal-inds', ['ema:20', 'ema:200']));
  const [view, setView] = useState<'kandle' | 'tv'>('kandle');
  const [accKey, setAccKey] = useState<string | null>(() => load('terminal-account-key', null));
  const [showWalls, setShowWalls] = useState<boolean>(() => load('terminal-walls', true));
  const [showScreener, setShowScreener] = useState<boolean>(() => load('terminal-screener', true));
  const [screenerCompact, setScreenerCompact] = useState<boolean>(() => load('terminal-screener-compact', true));
  const [tool, setTool] = useState<'none' | 'hline'>('none');
  const [drawings, setDrawings] = useState<number[]>([]);
  const [live, setLive] = useState<Candle | null>(null);
  const [picked, setPicked] = useState<{ price: number; n: number } | null>(null);
  const [preview, setPreview] = useState<{ price: number | null; sl: number | null; tp: number | null } | null>(null);
  const [confirm, setConfirm] = useState<Confirm | null>(null);
  const [stopsEdit, setStopsEdit] = useState<StopsEdit | null>(null);
  const [closeLimit, setCloseLimit] = useState<CloseLimit | null>(null);
  const [toast, setToast] = useState<{ text: string; ok: boolean; href?: string } | null>(null);
  const [botModal, setBotModal] = useState(false);
  const [busy, setBusy] = useState(false);
  const toastTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const notify = (text: string, ok: boolean, href?: string) => {
    setToast({ text, ok, href });
    qc.invalidateQueries({ queryKey: ['terminal-journal'] });  // отказы тоже попадают в журнал
    if (toastTimer.current) clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => setToast(null), ok ? 4000 : 9000);
  };
  const ask = (c: Omit<Confirm, 'resolve'>) => new Promise<boolean>(resolve => setConfirm({ ...c, resolve }));

  useEffect(() => { save('terminal-tf', tf); }, [tf]);
  useEffect(() => { save('terminal-inds', inds); }, [inds]);
  useEffect(() => {
    setDrawings(load(`terminal-draw-${symbol}`, []));
    setLive(null);
    router.replace(`/terminal?symbol=${symbol}`);
  }, [symbol]);  // eslint-disable-line react-hooks/exhaustive-deps
  const setDraw = (d: number[]) => { setDrawings(d); save(`terminal-draw-${symbol}`, d); };

  const { data: accounts = [] } = useQuery({
    queryKey: ['terminal-accounts'], queryFn: async () => (await terminalApi.accounts()).data,
  });
  useEffect(() => {
    if (accounts.length && !accounts.some(a => accountKey(a) === accKey)) setAccKey(accountKey(accounts[0]));
  }, [accounts, accKey]);
  useEffect(() => { if (accKey !== null) save('terminal-account-key', accKey); }, [accKey]);
  useEffect(() => { save('terminal-walls', showWalls); }, [showWalls]);
  useEffect(() => { save('terminal-screener', showScreener); }, [showScreener]);
  useEffect(() => { save('terminal-screener-compact', screenerCompact); }, [screenerCompact]);
  const account = accounts.find(a => accountKey(a) === accKey) ?? null;
  const ref: AccountRef | null = account ? { exchange: account.exchange, id: account.id } : null;
  const caps = account?.capabilities ?? { limit: true, cancel: true, amend: true, partial_close: true };

  const indSpec = useMemo(() => IND_PRESETS.map(p => p.k).filter(k => inds.includes(k)).join(','), [inds]);
  // график и стакан — с биржи счёта: Bitget для Bitget, иначе Bybit (Cryptorg исполняет на Bybit)
  const source: MarketSource = account?.exchange === 'bitget' ? 'bitget' : 'bybit';
  const { favorites } = useFavorites();
  const symbolsQ = useExchangeSymbols(source, false);
  useEffect(() => { setLive(null); }, [source]);
  const candlesQ = useQuery({
    queryKey: ['terminal-candles', source, symbol, tf, indSpec],
    queryFn: async () => (await terminalApi.candles({ symbol, timeframe: tf, bars: 1000, indicators: indSpec, source })).data,
    refetchInterval: 60_000, refetchOnWindowFocus: false, retry: 1,
  });
  // Личный поток биржи: пока жив, изменения счёта приходят сразу (account_changed), а опрос —
  // только запасной путь раз в 30 с. Нет потока (Cryptorg без ключа чтения, обрыв) — опрос раз в 5 с.
  const [liveAccount, setLiveAccount] = useState<string | null>(null);   // счёт, чей поток сейчас жив
  const streamLive = liveAccount === accKey;
  const stateQ = useQuery({
    queryKey: ['terminal-state', accKey],
    queryFn: async () => (await terminalApi.state(ref!)).data,
    enabled: ref !== null, refetchInterval: streamLive ? 30_000 : 5000, retry: 1,
  });
  useEffect(() => {
    if (!ref) return;
    const mine = (d: any) => d.exchange === ref.exchange && d.account_id === ref.id;
    const offChanged = wsClient.subscribe('account_changed', (d) => {
      if (mine(d)) {
        qc.invalidateQueries({ queryKey: ['terminal-state', accKey] });
        qc.invalidateQueries({ queryKey: ['terminal-fills', accKey] });
      }
    });
    const offStatus = wsClient.subscribe('account_stream', (d) => { if (mine(d)) setLiveAccount(d.live ? accKey : null); });
    const offClosed = wsClient.subscribe('__closed', () => setLiveAccount(null));
    const unwatch = wsClient.watchAccount(ref.exchange, ref.id);
    return () => { unwatch(); offChanged(); offStatus(); offClosed(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ref?.exchange, ref?.id]);
  // PnL и марк-цена позиций — по живому потоку биржи; размеры, стороны, ордера — с сервера
  const marks = useMarkPrices(source, (stateQ.data?.positions ?? []).map(p => p.symbol));
  const state = useMemo(() => withMarks(stateQ.data, marks), [stateQ.data, marks]);
  // исполнения по монете — стрелки на графике; глубина — сколько видно свечей (1000), но не больше 90 дней
  const tfMin = tf === 'D' ? 1440 : tf === 'W' ? 10080 : Number(tf) || 15;
  const spanDays = tfMin * 1000 / 1440;
  const fillDays = spanDays <= 7 ? 7 : spanDays <= 30 ? 30 : 90;
  const fillsQ = useQuery({
    queryKey: ['terminal-fills', accKey, symbol, fillDays],
    queryFn: async () => (await terminalHistoryApi.fills(ref!, symbol, fillDays)).data,
    enabled: ref !== null && view === 'kandle', refetchInterval: 60_000, refetchOnWindowFocus: false, retry: 0,
  });
  const refreshState = () => {
    qc.invalidateQueries({ queryKey: ['terminal-state', accKey] });
    qc.invalidateQueries({ queryKey: ['terminal-journal', accKey] });
    qc.invalidateQueries({ queryKey: ['terminal-fills', accKey] });
  };

  const onBar = useCallback((c: Candle) => setLive(c), []);
  const wsStatus = useKline(source, view === 'kandle' ? symbol : '', tf, onBar);
  const book = useOrderbook(source, view === 'kandle' ? symbol : '');
  const lastPrice = live?.close ?? candlesQ.data?.candles.at(-1)?.close ?? null;
  // плиты перерисовываются, только когда меняется набор их цен — не на каждое обновление стакана
  const wallsNow = useMemo(() => (showWalls ? walls(book) : []), [book, showWalls]);
  const wallKey = wallsNow.map(w => `${w.side}${w.price}`).join(',');
  const bookWalls = useMemo(() => wallsNow, [wallKey]);  // eslint-disable-line react-hooks/exhaustive-deps

  // линии графика — по снимку сервера: пересоздавать их 4 раза в секунду нельзя, сорвётся перетаскивание
  const symPositions = (stateQ.data?.positions ?? []).filter(p => p.symbol === symbol);
  const symOrders = (state?.orders ?? []).filter(o => o.symbol === symbol);
  const blockedSides = (state?.bot_managed ?? []).filter(b => b.symbol === symbol).map(b => b.side);

  const lines: ChartLine[] = useMemo(() => {
    const out: ChartLine[] = [];
    for (const p of symPositions) {
      const own = !p.bot;
      const tag = p.side === 'LONG' ? 'Лонг' : 'Шорт';
      out.push({ id: `avg:${p.side}`, price: p.avg_price, color: p.side === 'LONG' ? '#5fe3bd' : '#f47b69', style: 'solid',
        title: `${tag} ${p.size} · ${fmtUsd(p.unrealized_pnl, true)}$${p.bot ? ` · бот #${p.bot.bot_id}` : ''}` });
      if (p.stop_loss) out.push({ id: `sl:${p.side}`, price: p.stop_loss, color: '#ef4444', style: 'dashed', title: 'SL', draggable: own });
      if (p.take_profit) out.push({ id: `tp:${p.side}`, price: p.take_profit, color: '#22c55e', style: 'dashed', title: 'TP', draggable: own });
      if (p.liq_price) out.push({ id: `liq:${p.side}`, price: p.liq_price, color: '#f59e0b', style: 'dotted', title: 'ликв.' });
    }
    for (const o of symOrders) {
      if (o.kind || !o.price) continue;
      out.push({ id: `ord:${o.order_id}`, price: o.price, color: o.side === 'Buy' ? '#5fe3bd' : '#f47b69', style: 'dotted',
        title: `${o.side === 'Buy' ? 'покупка' : 'продажа'} ${o.qty}`, draggable: caps.amend });
    }
    for (const w of bookWalls) {
      out.push({ id: `wall:${w.side}:${w.price}`, price: w.price, color: 'rgba(176,120,225,.8)', style: 'solid',
        title: `плита ${w.size >= 1000 ? `${(w.size / 1000).toFixed(1)}K` : w.size.toFixed(1)}` });
    }
    if (preview) {
      if (preview.price) out.push({ id: 'pv:price', price: preview.price, color: '#94a3b8', style: 'dotted', title: 'вход' });
      if (preview.sl) out.push({ id: 'pv:sl', price: preview.sl, color: '#ef4444', style: 'dotted', title: 'SL?' });
      if (preview.tp) out.push({ id: 'pv:tp', price: preview.tp, color: '#22c55e', style: 'dotted', title: 'TP?' });
    }
    return out;
  }, [stateQ.data, symbol, preview, bookWalls, caps.amend]);  // eslint-disable-line react-hooks/exhaustive-deps

  // ---------- действия ----------

  const placeOrder = async (o: Omit<OrderPayload, 'client_id'>) => {
    if (!ref) return;
    const entry = o.order_type === 'limit' ? o.price! : lastPrice;
    const risk = entry && o.stop_loss ? o.amount_usdt * Math.abs(entry - o.stop_loss) / entry : null;
    const acc = account;
    const ok = await ask({
      title: `${o.side === 'LONG' ? 'Лонг' : 'Шорт'} ${o.symbol} — ${o.order_type === 'market' ? 'по рынку' : `лимит ${fmtPrice(o.price)}`}`,
      rows: [
        ['Аккаунт', `${acc ? EXCHANGE_NAME[acc.exchange] : ''} · ${acc?.name}${acc?.testnet ? ' (testnet)' : ''}`],
        ['Размер', `${o.amount_usdt} USDT · плечо ${o.leverage}x · маржа ${(o.amount_usdt / o.leverage).toFixed(2)} $`],
        ['Цена', o.order_type === 'market' ? `≈ ${fmtPrice(lastPrice)}` : fmtPrice(o.price)],
        ['Стоп', o.stop_loss ? `${fmtPrice(o.stop_loss)}${risk ? ` · риск −${risk.toFixed(2)} $` : ''}` : 'нет'],
        ['Тейк', o.take_profit ? fmtPrice(o.take_profit) : 'нет'],
      ],
      ok: o.side === 'LONG' ? 'Купить' : 'Продать', danger: o.side === 'SHORT',
    });
    if (!ok) return;
    setBusy(true);
    try {
      const r = await terminalApi.place(ref, { ...o, client_id: uid() });
      notify(r.data.qty ? `Ордер исполнен/принят: ${r.data.qty} ${o.symbol}` : 'Ордер принят', true);
      refreshState();
    } catch (e) { notify(apiError(e), false); } finally { setBusy(false); }
  };

  const closePos = async (p: TerminalPosition, fraction: number) => {
    if (!ref) return;
    const ok = await ask({
      title: `Закрыть ${fraction === 1 ? 'позицию' : `${fraction * 100}% позиции`} ${p.symbol} ${p.side}`,
      rows: [['Размер', `${p.size}`], ['PnL сейчас', `${fmtUsd(p.unrealized_pnl, true)} $`], ['Как', 'по рынку, только уменьшение']],
      ok: 'Закрыть', danger: true,
    });
    if (!ok) return;
    try {
      await terminalApi.close(ref, { symbol: p.symbol, side: p.side, fraction });
      notify('Закрытие отправлено', true);
      refreshState();
    } catch (e) { notify(apiError(e), false); }
  };

  const sendCloseLimit = async () => {
    if (!closeLimit || !ref) return;
    const price = Number(closeLimit.price.replace(',', '.'));
    if (!isFinite(price) || price <= 0) { notify('Укажите цену', false); return; }
    try {
      await terminalApi.close(ref, { symbol: closeLimit.p.symbol, side: closeLimit.p.side, fraction: closeLimit.fraction, price });
      notify(`Лимит на закрытие выставлен по ${fmtPrice(price)}`, true);
      setCloseLimit(null);
      refreshState();
    } catch (e) { notify(apiError(e), false); }
  };

  // двойной клик по графику, пока открыто окно закрытия лимитом, — цена туда
  useEffect(() => {
    if (picked && closeLimit) setCloseLimit(c => (c ? { ...c, price: fmtPrice(picked.price) } : c));
  }, [picked]);  // eslint-disable-line react-hooks/exhaustive-deps

  const cancelOrder = async (o: TerminalOrder) => {
    if (!ref) return;
    try {
      await terminalApi.cancel(ref, o.order_id, o.symbol);
      notify('Ордер отменён', true);
      refreshState();
    } catch (e) { notify(apiError(e), false); }
  };

  const saveStops = async () => {
    if (!stopsEdit || !ref) return;
    const parse = (s: string) => (s.trim() === '' ? 0 : Number(s.replace(',', '.')));
    try {
      await terminalApi.stops(ref, { symbol: stopsEdit.p.symbol, side: stopsEdit.p.side,
        stop_loss: parse(stopsEdit.sl), take_profit: parse(stopsEdit.tp) });
      notify('SL/TP обновлены', true);
      setStopsEdit(null);
      refreshState();
    } catch (e) { notify(apiError(e), false); }
  };

  /** Перетащили линию на графике: SL/TP позиции или лимитный ордер */
  const onLineDrop = async (id: string, price: number): Promise<boolean> => {
    if (!ref) return false;
    const acc = ref;
    const [kind, target] = id.split(':');
    if (kind === 'sl' || kind === 'tp') {
      const p = symPositions.find(x => x.side === target);
      if (!p) return false;
      const ok = await ask({ title: `Перенести ${kind === 'sl' ? 'стоп' : 'тейк'} ${p.symbol} ${p.side}`,
        rows: [['Было', fmtPrice(kind === 'sl' ? p.stop_loss : p.take_profit)], ['Станет', fmtPrice(price)]], ok: 'Перенести' });
      if (!ok) return false;
      try {
        await terminalApi.stops(acc, { symbol: p.symbol, side: p.side, ...(kind === 'sl' ? { stop_loss: price } : { take_profit: price }) });
        notify('Перенесено', true);
        refreshState();
        return true;
      } catch (e) { notify(apiError(e), false); return false; }
    }
    if (kind === 'ord') {
      const o = symOrders.find(x => x.order_id === target);
      if (!o) return false;
      const ok = await ask({ title: `Перенести лимитный ордер ${o.symbol}`,
        rows: [['Было', fmtPrice(o.price)], ['Станет', fmtPrice(price)]], ok: 'Перенести' });
      if (!ok) return false;
      try {
        await terminalApi.amend(acc, o.order_id, o.symbol, price);
        notify('Ордер перенесён', true);
        refreshState();
        return true;
      } catch (e) { notify(apiError(e), false); return false; }
    }
    return false;
  };

  const bal = state?.balance;

  return (
    <div className="min-h-screen bg-[#05080a] text-gray-200">
      <Navbar />
      <div className="px-3 py-2 flex flex-wrap items-center gap-2 border-b border-[#1d292f] bg-[#0b1013] text-sm">
        <SymbolPicker symbol={symbol} src={source} onSelect={setSymbol} />
        <div className="flex gap-1 overflow-x-auto max-w-[45vw]">
          {(favorites.length ? favorites : QUICK).map(s => {
            const missing = !!symbolsQ.data && !symbolsQ.data.symbols.some(r => r.symbol === s);
            return (
              <button key={s} disabled={missing} onClick={() => setSymbol(s)}
                title={missing ? `${s} нет на ${source === 'bitget' ? 'Bitget' : 'Bybit'}` : !favorites.length ? 'добавь ★ в списке монет — здесь будет твоё избранное' : undefined}
                className={`px-1.5 py-0.5 rounded text-xs whitespace-nowrap ${missing ? 'text-gray-700 cursor-not-allowed'
                  : s === symbol ? 'bg-[#1c2a30] text-white' : 'text-gray-400 hover:text-white'}`}>
                {s.replace('USDT', '')}
              </button>
            );
          })}
        </div>
        <span className="font-mono text-lg text-white ml-2">{fmtPrice(lastPrice)}</span>
        <span title={`поток цен ${source === 'bitget' ? 'Bitget' : 'Bybit'}`} className={`w-2 h-2 rounded-full ${wsStatus === 'live' ? 'bg-[#27ab9c]' : wsStatus === 'connecting' ? 'bg-amber-400' : 'bg-red-500'}`} />
        <button onClick={() => setBotModal(true)} title={`создать бота на ${symbol}`}
          className="flex items-center gap-1 ml-2 px-2 py-0.5 rounded text-xs bg-[#0c2523] text-[#5fe3bd] hover:bg-[#123431]">
          <Plus size={12} />Бот
        </button>
        <div className="flex gap-1 ml-3">
          {TIMEFRAMES.map(t => (
            <button key={t.v} onClick={() => setTf(t.v)}
              className={`px-2 py-0.5 rounded text-xs ${tf === t.v ? 'bg-[#1c2a30] text-white' : 'text-gray-400 hover:text-white'}`}>{t.l}</button>
          ))}
        </div>
        <button onClick={() => setShowScreener(!showScreener)} title="волатильные монеты топ-50 Bybit"
          className={`ml-auto px-2 py-0.5 rounded text-xs ${showScreener ? 'bg-[#1c2a30] text-white' : 'text-gray-400 hover:text-white'}`}>Скринер</button>
        <div className="flex gap-1">
          {(['kandle', 'tv'] as const).map(v => (
            <button key={v} onClick={() => setView(v)}
              className={`px-2 py-0.5 rounded text-xs ${view === v ? 'bg-[#1c2a30] text-white' : 'text-gray-400 hover:text-white'}`}>
              {v === 'kandle' ? 'Торговля' : 'Анализ TradingView'}
            </button>
          ))}
        </div>
        <select value={accKey ?? ''} onChange={e => setAccKey(e.target.value)}
          className="bg-[#10181c] border border-[#1d292f] rounded px-2 py-1 text-xs">
          {accounts.length === 0 && <option value="">нет аккаунтов</option>}
          {accounts.map(a => (
            <option key={accountKey(a)} value={accountKey(a)}>
              {EXCHANGE_NAME[a.exchange]} · {a.name}{a.testnet ? ' (testnet)' : ''}
            </option>
          ))}
        </select>
      </div>

      {view === 'kandle' && (
        <div className="px-3 py-1.5 flex flex-wrap items-center gap-1 border-b border-[#1d292f] bg-[#0b1013] text-xs">
          <button title="курсор" onClick={() => setTool('none')} className={`p-1 rounded ${tool === 'none' ? 'bg-[#1c2a30]' : ''}`}><MousePointer2 size={14} /></button>
          <button title="горизонтальная линия: клик — поставить, тянуть — двигать, правый клик — удалить" onClick={() => setTool('hline')}
            className={`p-1 rounded ${tool === 'hline' ? 'bg-[#1c2a30]' : ''}`}><Minus size={14} /></button>
          <button title="удалить свои линии" onClick={() => setDraw([])} className="p-1 rounded"><Trash2 size={14} /></button>
          <span className="w-px h-4 bg-[#1d292f] mx-2" />
          {IND_PRESETS.map(p => (
            <button key={p.k} onClick={() => setInds(inds.includes(p.k) ? inds.filter(x => x !== p.k) : [...inds, p.k])}
              className={`px-2 py-0.5 rounded ${inds.includes(p.k) ? 'bg-[#0c2523] text-[#5fe3bd]' : 'text-gray-400 hover:text-white'}`}>{p.l}</button>
          ))}
          <button onClick={() => setShowWalls(!showWalls)}
            className={`px-2 py-0.5 rounded ml-2 ${showWalls ? 'bg-[#1f1530] text-[#d6b4f5]' : 'text-gray-400 hover:text-white'}`}
            title="крупные заявки стакана линиями на графике">Плиты</button>
          <span className="ml-auto text-gray-500">двойной клик — цена в лимит · линии SL/TP и ордеров тянутся мышью</span>
        </div>
      )}

      <div className="flex flex-col lg:flex-row">
        {showScreener && (
          <div className={`${screenerCompact ? 'lg:w-44' : 'lg:w-72'} h-[40vh] lg:h-auto lg:max-h-[calc(62vh+260px)] border-r border-[#1d292f] bg-[#0b1013] shrink-0`}>
            <ScreenerPanel symbol={symbol} onSelect={s => setSymbol(s)}
              compact={screenerCompact} onToggleCompact={() => setScreenerCompact(!screenerCompact)} />
          </div>
        )}
        <div className="flex-1 min-w-0 flex flex-col">
          <div className="h-[62vh] min-h-[440px] bg-[#0b1013]">
            {view === 'tv' ? <TradingViewWidget symbol={symbol} timeframe={tf} source={source} /> : candlesQ.data ? (
              <TerminalChart data={candlesQ.data} live={live} lines={lines} fills={fillsQ.data?.fills} drawings={drawings} tool={tool}
                onDrawingTool={() => setTool('none')}
                onAddDrawing={p => setDraw([...drawings, p])}
                onRemoveDrawing={i => setDraw(drawings.filter((_, j) => j !== i))}
                onMoveDrawing={(i, p) => setDraw(drawings.map((x, j) => (j === i ? p : x)))}
                onLineDrop={onLineDrop}
                onPickPrice={p => setPicked({ price: p, n: Date.now() })} />
            ) : (
              <div className="h-full flex items-center justify-center text-gray-500">
                {candlesQ.error ? apiError(candlesQ.error) : 'Загрузка свечей…'}
              </div>
            )}
          </div>
          <div className="border-t border-[#1d292f] bg-[#0b1013]">
            <AccountTabs state={state} account={ref} caps={caps} onSelectSymbol={s => setSymbol(s)}
              onClose={closePos} onEditStops={p => setStopsEdit({ p, sl: p.stop_loss ? String(p.stop_loss) : '', tp: p.take_profit ? String(p.take_profit) : '' })}
              onCloseLimit={p => setCloseLimit({ p, price: fmtPrice(picked && picked.n > Date.now() - 60_000 ? picked.price : p.mark_price), fraction: 1 })}
              onCancel={cancelOrder} />
            {stateQ.error && <div className="px-3 py-2 text-xs text-red-400">{apiError(stateQ.error)}</div>}
          </div>
        </div>

        {view === 'kandle' && (
          <div className="lg:w-56 border-l border-[#1d292f] bg-[#0b1013] py-1">
            <OrderBook book={book} onPick={p => setPicked({ price: p, n: Date.now() })} />
          </div>
        )}
        <aside className="lg:w-80 border-l border-[#1d292f] bg-[#0b1013] p-3 flex flex-col gap-4">
          <div className="text-xs font-mono space-y-0.5">
            <div className="flex justify-between"><span className="text-gray-500">Капитал</span><span>{fmtUsd(bal?.equity)} $</span></div>
            <div className="flex justify-between"><span className="text-gray-500">Свободно</span><span>{fmtUsd(bal?.available)} $</span></div>
            <div className="flex justify-between"><span className="text-gray-500">Нереализ. PnL</span>
              <span className={(bal?.unrealized_pnl ?? 0) >= 0 ? 'text-[#5fe3bd]' : 'text-[#f47b69]'}>{fmtUsd(bal?.unrealized_pnl, true)} $</span></div>
            {state?.balance_error && <div className="text-red-400">{state.balance_error}</div>}
          </div>
          {accounts.length === 0 ? (
            <div className="text-xs text-gray-400">Чтобы торговать, добавьте ключ биржи с правом торговли (без вывода) в Exchange Accounts
              (Bybit, Bitget, Cryptorg). Для пробы — ключ testnet Bybit.</div>
          ) : (
            <>
              {account?.warning && <div className="text-xs text-amber-400">{account.warning}</div>}
              {account?.exchange === 'bitget' && (
                <div className="text-[11px] text-gray-500">Bitget: график, стакан и ордера — Bitget.</div>
              )}
              {account?.exchange === 'cryptorg' && (
                <div className="text-[11px] text-gray-500">Cryptorg: только по рынку, закрытие целиком; SL/TP уходят в % от цены.</div>
              )}
              <OrderPanel symbol={symbol} lastPrice={lastPrice} available={bal?.available ?? null} pickedPrice={picked}
                allowLimit={caps.limit} blockedSides={blockedSides} disabled={busy || !ref} onSubmit={placeOrder} onPreview={setPreview} />
            </>
          )}
          {toast && (
            <div className={`text-xs rounded p-2 ${toast.ok ? 'bg-[#0c2523] text-[#5fe3bd]' : 'bg-[#28161a] text-[#f47b69]'}`}>
              {toast.text}
              {toast.href && <Link href={toast.href} className="ml-2 underline">открыть</Link>}
            </div>
          )}
        </aside>
      </div>

      {botModal && (
        <CreateBotModal onClose={() => setBotModal(false)}
          initial={{ symbol, exchange: account?.exchange, accountId: account?.id }}
          onCreated={(b, done) => notify(`Бот «${b.name}» ${done}`, true, '/bots')} />
      )}

      {confirm && (
        <div className="fixed inset-0 bg-black/60 flex items-center justify-center z-50" onClick={() => { confirm.resolve(false); setConfirm(null); }}>
          <div className="bg-[#10181c] border border-[#29383f] rounded-lg p-4 w-[360px] text-sm" onClick={e => e.stopPropagation()}>
            <div className="font-semibold text-white mb-3">{confirm.title}</div>
            <div className="space-y-1 font-mono text-xs mb-4">
              {confirm.rows.map(([k, v]) => <div key={k} className="flex justify-between gap-3"><span className="text-gray-400">{k}</span><span className="text-right">{v}</span></div>)}
            </div>
            <div className="flex gap-2 justify-end">
              <button onClick={() => { confirm.resolve(false); setConfirm(null); }} className="px-3 py-1.5 rounded bg-[#152025]">Отмена</button>
              <button autoFocus onClick={() => { confirm.resolve(true); setConfirm(null); }}
                className={`px-3 py-1.5 rounded text-white ${confirm.danger ? 'bg-[#c4504a]' : 'bg-[#1f8f82]'}`}>{confirm.ok}</button>
            </div>
          </div>
        </div>
      )}

      {closeLimit && (
        <div className="fixed inset-0 bg-black/40 flex items-start justify-end z-50 p-4 pointer-events-none">
          <div className="pointer-events-auto bg-[#10181c] border border-[#29383f] rounded-lg p-4 w-[320px] text-sm mt-24">
            <div className="font-semibold text-white mb-1">Закрыть лимитом · {closeLimit.p.symbol} {closeLimit.p.side}</div>
            <div className="text-xs text-gray-400 mb-3">
              вход {fmtPrice(closeLimit.p.avg_price)} · сейчас {fmtPrice(closeLimit.p.mark_price)} · двойной клик по графику — цена сюда
            </div>
            <input value={closeLimit.price} onChange={e => setCloseLimit({ ...closeLimit, price: e.target.value })} placeholder="цена"
              className="w-full bg-[#0b1013] border border-[#1d292f] rounded px-2 py-1.5 font-mono mb-2" />
            <div className="grid grid-cols-4 gap-1 mb-2">
              {[0.25, 0.5, 0.75, 1].map(f => (
                <button key={f} onClick={() => setCloseLimit({ ...closeLimit, fraction: f })}
                  className={`text-xs py-1 rounded ${closeLimit.fraction === f ? 'bg-[#1c2a30] text-white' : 'bg-[#0b1013] text-gray-400'}`}>{f * 100}%</button>
              ))}
            </div>
            {(() => {
              const pr = Number(closeLimit.price.replace(',', '.'));
              if (!isFinite(pr) || pr <= 0) return null;
              const dir = closeLimit.p.side === 'LONG' ? 1 : -1;
              const pnl = (pr - closeLimit.p.avg_price) * dir * closeLimit.p.size * closeLimit.fraction;
              return <div className={`text-xs font-mono mb-3 ${pnl >= 0 ? 'text-[#5fe3bd]' : 'text-[#f47b69]'}`}>
                результат по этой цене ≈ {fmtUsd(pnl, true)} $ (без комиссии)</div>;
            })()}
            <div className="flex gap-2 justify-end">
              <button onClick={() => setCloseLimit(null)} className="px-3 py-1.5 rounded bg-[#152025]">Отмена</button>
              <button onClick={sendCloseLimit} className="px-3 py-1.5 rounded bg-[#1f8f82] text-white">Выставить</button>
            </div>
          </div>
        </div>
      )}

      {stopsEdit && (
        <div className="fixed inset-0 bg-black/60 flex items-center justify-center z-50" onClick={() => setStopsEdit(null)}>
          <div className="bg-[#10181c] border border-[#29383f] rounded-lg p-4 w-[340px] text-sm" onClick={e => e.stopPropagation()}>
            <div className="font-semibold text-white mb-1">SL / TP · {stopsEdit.p.symbol} {stopsEdit.p.side}</div>
            <div className="text-xs text-gray-400 mb-3">вход {fmtPrice(stopsEdit.p.avg_price)} · сейчас {fmtPrice(stopsEdit.p.mark_price)} · пусто — снять</div>
            <div className="grid grid-cols-2 gap-2 mb-4">
              <input value={stopsEdit.sl} onChange={e => setStopsEdit({ ...stopsEdit, sl: e.target.value })} placeholder="SL"
                className="bg-[#0b1013] border border-[#1d292f] rounded px-2 py-1.5 font-mono" />
              <input value={stopsEdit.tp} onChange={e => setStopsEdit({ ...stopsEdit, tp: e.target.value })} placeholder="TP"
                className="bg-[#0b1013] border border-[#1d292f] rounded px-2 py-1.5 font-mono" />
            </div>
            <div className="flex gap-2 justify-end">
              <button onClick={() => setStopsEdit(null)} className="px-3 py-1.5 rounded bg-[#152025]">Отмена</button>
              <button onClick={saveStops} className="px-3 py-1.5 rounded bg-[#1f8f82] text-white">Сохранить</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default function TerminalPage() {
  return <Suspense><Terminal /></Suspense>;
}
