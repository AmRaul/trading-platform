'use client';

import { useEffect, useRef, useState } from 'react';
import type { Candle } from '@/lib/terminal';
import { FEEDS, parseWs, type MarketSource } from './marketFeeds';

/** Живая свеча USDT-перпа по монете и ТФ с биржи source; status — есть ли поток. */
export function useKline(source: MarketSource, symbol: string, timeframe: string, onBar: (c: Candle) => void) {
  const [status, setStatus] = useState<'connecting' | 'live' | 'down'>('connecting');
  const onBarRef = useRef(onBar);
  onBarRef.current = onBar;

  useEffect(() => {
    if (!symbol) return;
    const feed = FEEDS[source];
    let ws: WebSocket | null = null;
    let ping: ReturnType<typeof setInterval> | null = null;
    let retry: ReturnType<typeof setTimeout> | null = null;
    let urlIdx = 0;
    let attempts = 0;
    let closed = false;

    const connect = () => {
      setStatus('connecting');
      const sock = new WebSocket(feed.urls[urlIdx]);
      ws = sock;
      let opened = false;
      sock.onopen = () => {
        opened = true;
        attempts = 0;
        sock.send(feed.klineSub(symbol, timeframe));
        ping = setInterval(() => sock.readyState === 1 && sock.send(feed.ping), feed.pingMs);
        setStatus('live');
      };
      sock.onmessage = ev => {
        const bars = feed.parseKline(parseWs(ev.data));
        if (bars) for (const b of bars) onBarRef.current(b);
      };
      sock.onclose = () => {
        if (ping) clearInterval(ping);
        if (closed) return;
        setStatus('down');
        if (!opened) urlIdx = (urlIdx + 1) % feed.urls.length;  // адрес не открылся — пробуем другой
        attempts += 1;
        retry = setTimeout(connect, Math.min(30_000, 1000 * 2 ** Math.min(attempts, 5)));
      };
    };
    connect();
    return () => {
      closed = true;
      if (ping) clearInterval(ping);
      if (retry) clearTimeout(retry);
      ws?.close();
    };
  }, [source, symbol, timeframe]);

  return status;
}
