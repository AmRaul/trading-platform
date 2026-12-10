'use client';

import { useEffect, useState } from 'react';

const URLS = ['wss://stream.bybit.com/v5/public/linear', 'wss://stream.bytick.com/v5/public/linear'];
const DEPTH = 50;
const EMIT_MS = 250;  // перерисовка не чаще 4 раз в секунду — стакан на Bybit меняется каждые 20 мс

export interface BookLevel { price: number; size: number }
export interface Book { bids: BookLevel[]; asks: BookLevel[]; ts: number }

/** Стакан Bybit (USDT-перп), 50 уровней: снимок + изменения из публичного потока. */
export function useBybitOrderbook(symbol: string): Book | null {
  const [book, setBook] = useState<Book | null>(null);

  useEffect(() => {
    if (!symbol) return;
    setBook(null);
    const bids = new Map<string, number>();
    const asks = new Map<string, number>();
    let ws: WebSocket | null = null;
    let ping: ReturnType<typeof setInterval> | null = null;
    let retry: ReturnType<typeof setTimeout> | null = null;
    let emit: ReturnType<typeof setInterval> | null = null;
    let dirty = false;
    let ts = 0;
    let urlIdx = 0;
    let closed = false;

    const apply = (side: Map<string, number>, rows: [string, string][]) => {
      for (const [p, s] of rows) {
        if (Number(s) === 0) side.delete(p);
        else side.set(p, Number(s));
      }
    };
    const levels = (side: Map<string, number>, desc: boolean) =>
      Array.from(side, ([p, s]) => ({ price: Number(p), size: s }))
        .sort((a, b) => (desc ? b.price - a.price : a.price - b.price));

    emit = setInterval(() => {
      if (!dirty) return;
      dirty = false;
      setBook({ bids: levels(bids, true), asks: levels(asks, false), ts });
    }, EMIT_MS);

    const connect = () => {
      const sock = new WebSocket(URLS[urlIdx]);
      ws = sock;
      let opened = false;
      sock.onopen = () => {
        opened = true;
        sock.send(JSON.stringify({ op: 'subscribe', args: [`orderbook.${DEPTH}.${symbol}`] }));
        ping = setInterval(() => sock.readyState === 1 && sock.send(JSON.stringify({ op: 'ping' })), 20_000);
      };
      sock.onmessage = ev => {
        const msg = JSON.parse(ev.data);
        if (!msg.topic?.startsWith('orderbook.') || !msg.data) return;
        if (msg.type === 'snapshot') { bids.clear(); asks.clear(); }
        apply(bids, msg.data.b ?? []);
        apply(asks, msg.data.a ?? []);
        ts = msg.ts;
        dirty = true;
      };
      sock.onclose = () => {
        if (ping) clearInterval(ping);
        if (closed) return;
        if (!opened) urlIdx = (urlIdx + 1) % URLS.length;
        retry = setTimeout(connect, 2000);  // после переподключения придёт новый снимок
      };
    };
    connect();
    return () => {
      closed = true;
      if (ping) clearInterval(ping);
      if (retry) clearTimeout(retry);
      if (emit) clearInterval(emit);
      ws?.close();
    };
  }, [symbol]);

  return book;
}

/** Крупнейшие заявки стакана («плиты»): уровни, где объём в mult раз больше медианы своей стороны. */
export function walls(book: Book | null, top = 3, mult = 5): { price: number; size: number; side: 'bid' | 'ask' }[] {
  if (!book) return [];
  const pick = (lv: BookLevel[], side: 'bid' | 'ask') => {
    if (lv.length < 10) return [];
    const sizes = lv.map(l => l.size).sort((a, b) => a - b);
    const med = sizes[Math.floor(sizes.length / 2)];
    return lv.filter(l => l.size >= med * mult).sort((a, b) => b.size - a.size).slice(0, top).map(l => ({ ...l, side }));
  };
  return [...pick(book.bids, 'bid'), ...pick(book.asks, 'ask')];
}
