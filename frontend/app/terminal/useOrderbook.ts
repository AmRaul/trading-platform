'use client';

import { useEffect, useState } from 'react';
import { FEEDS, parseWs, type MarketSource } from './marketFeeds';

const DEPTH = 50;        // уровней на сторону в отображении (Bitget присылает до 200)
const EMIT_MS = 250;     // перерисовка не чаще 4 раз в секунду — стакан меняется каждые 20–100 мс

export interface BookLevel { price: number; size: number }
export interface Book { bids: BookLevel[]; asks: BookLevel[]; ts: number }

/** Стакан USDT-перпа с биржи source: снимок + изменения из публичного потока. */
export function useOrderbook(source: MarketSource, symbol: string): Book | null {
  const [book, setBook] = useState<Book | null>(null);

  useEffect(() => {
    if (!symbol) return;
    setBook(null);
    const feed = FEEDS[source];
    // ключ — число: у Bitget одна цена может прийти как «60.25» и «60.250»
    const bids = new Map<number, number>();
    const asks = new Map<number, number>();
    let ws: WebSocket | null = null;
    let ping: ReturnType<typeof setInterval> | null = null;
    let retry: ReturnType<typeof setTimeout> | null = null;
    let dirty = false;
    let ts = 0;
    let urlIdx = 0;
    let closed = false;

    const apply = (side: Map<number, number>, rows: BookLevel[]) => {
      for (const { price, size } of rows) {
        if (size === 0) side.delete(price);
        else side.set(price, size);
      }
    };
    const levels = (side: Map<number, number>, desc: boolean) =>
      Array.from(side, ([price, size]) => ({ price, size }))
        .sort((a, b) => (desc ? b.price - a.price : a.price - b.price))
        .slice(0, DEPTH);

    const emit = setInterval(() => {
      if (!dirty) return;
      dirty = false;
      setBook({ bids: levels(bids, true), asks: levels(asks, false), ts });
    }, EMIT_MS);

    const connect = () => {
      const sock = new WebSocket(feed.urls[urlIdx]);
      ws = sock;
      let opened = false;
      sock.onopen = () => {
        opened = true;
        sock.send(feed.bookSub(symbol));
        ping = setInterval(() => sock.readyState === 1 && sock.send(feed.ping), feed.pingMs);
      };
      sock.onmessage = ev => {
        const m = feed.parseBook(parseWs(ev.data));
        if (!m) return;
        if (m.snapshot) { bids.clear(); asks.clear(); }
        apply(bids, m.bids);
        apply(asks, m.asks);
        ts = m.ts;
        dirty = true;
      };
      sock.onclose = () => {
        if (ping) clearInterval(ping);
        if (closed) return;
        if (!opened) urlIdx = (urlIdx + 1) % feed.urls.length;
        retry = setTimeout(connect, 2000);  // после переподключения придёт новый снимок
      };
    };
    connect();
    return () => {
      closed = true;
      if (ping) clearInterval(ping);
      if (retry) clearTimeout(retry);
      clearInterval(emit);
      ws?.close();
    };
  }, [source, symbol]);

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
