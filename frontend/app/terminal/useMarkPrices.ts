'use client';

import { useEffect, useState } from 'react';
import type { TerminalState } from '@/lib/terminal';
import { FEEDS, parseWs, type MarketSource } from './marketFeeds';

/** Марк-цены монет открытых позиций с публичного потока биржи — PnL двигается с каждым тиком, как у Bybit.
 *  Без этого PnL обновлялся только с перечитыванием счёта: при живом личном потоке — раз в 30 с
 *  (события счёта приходят на сделки, а не на движение цены). Экран — не чаще 4 раз в секунду. */
export function useMarkPrices(source: MarketSource, symbols: string[]): Record<string, number> {
  const key = Array.from(new Set(symbols)).sort().join(',');
  // чьи цены: сменили счёт (у Bitget свои) или набор монет — старые не показываем, пока не пришли новые
  const [got, setGot] = useState<{ owner: string; marks: Record<string, number> }>({ owner: '', marks: {} });

  useEffect(() => {
    if (!key) return;
    const owner = `${source}|${key}`;
    const list = key.split(',');
    const feed = FEEDS[source];
    const pending: Record<string, number> = {};
    let dirty = false;
    let ws: WebSocket | null = null;
    let ping: ReturnType<typeof setInterval> | null = null;
    let retry: ReturnType<typeof setTimeout> | null = null;
    let urlIdx = 0;
    let attempts = 0;
    let closed = false;
    const paint = setInterval(() => { if (dirty) { dirty = false; setGot({ owner, marks: { ...pending } }); } }, 250);

    const subs = source === 'bitget'
      ? [JSON.stringify({ op: 'subscribe', args: list.map(s => ({ instType: 'USDT-FUTURES', channel: 'ticker', instId: s })) })]
      // по 10 тем в одной подписке — лимит Bybit на запрос
      : Array.from({ length: Math.ceil(list.length / 10) }, (_, i) =>
        JSON.stringify({ op: 'subscribe', args: list.slice(i * 10, i * 10 + 10).map(s => `tickers.${s}`) }));

    const handle = (m: any) => {
      let symbol: string | undefined, mark: number | undefined;
      if (source === 'bitget') {
        if (m?.arg?.channel !== 'ticker' || !Array.isArray(m.data) || !m.data[0]) return;
        symbol = m.data[0].instId ?? m.arg.instId;
        mark = Number(m.data[0].markPrice);
      } else {
        if (typeof m?.topic !== 'string' || !m.topic.startsWith('tickers.') || !m.data) return;
        symbol = m.topic.slice(8);
        // в изменениях (delta) присылают только поменявшиеся поля
        if (m.data.markPrice === undefined) return;
        mark = Number(m.data.markPrice);
      }
      if (symbol && mark && isFinite(mark) && mark > 0) { pending[symbol] = mark; dirty = true; }
    };

    const connect = () => {
      const sock = new WebSocket(feed.urls[urlIdx]);
      ws = sock;
      let opened = false;
      sock.onopen = () => {
        opened = true;
        attempts = 0;
        subs.forEach(s => sock.send(s));
        ping = setInterval(() => sock.readyState === 1 && sock.send(feed.ping), feed.pingMs);
      };
      sock.onmessage = ev => handle(parseWs(ev.data));
      sock.onclose = () => {
        if (ping) clearInterval(ping);
        if (closed) return;
        if (!opened) urlIdx = (urlIdx + 1) % feed.urls.length;
        attempts += 1;
        retry = setTimeout(connect, Math.min(30_000, 1000 * 2 ** Math.min(attempts, 5)));
      };
    };
    connect();
    return () => {
      closed = true;
      clearInterval(paint);
      if (ping) clearInterval(ping);
      if (retry) clearTimeout(retry);
      ws?.close();
    };
  }, [source, key]);

  return got.owner === `${source}|${key}` ? got.marks : NONE;
}

const NONE: Record<string, number> = {};

/** Состояние счёта по живым марк-ценам: к PnL биржи прибавляем движение марк-цены с её снимка
 *  (комиссии и прочее, что биржа уже учла, остаются); на ту же разницу — PnL и капитал счёта. */
export function withMarks(state: TerminalState | undefined, marks: Record<string, number>): TerminalState | undefined {
  if (!state || !Object.keys(marks).length) return state;
  let delta = 0;
  const positions = state.positions.map(p => {
    const mark = marks[p.symbol];
    if (!mark) return p;
    const d = (mark - p.mark_price) * p.size * (p.side === 'LONG' ? 1 : -1);
    delta += d;
    return { ...p, mark_price: mark, unrealized_pnl: p.unrealized_pnl + d };
  });
  const b = state.balance;
  const balance = b && delta ? {
    ...b,
    unrealized_pnl: b.unrealized_pnl === null ? null : b.unrealized_pnl + delta,
    equity: b.equity === null ? null : b.equity + delta,
  } : b;
  return { ...state, positions, balance };
}
