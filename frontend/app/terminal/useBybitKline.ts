'use client';

import { useEffect, useRef, useState } from 'react';
import type { Candle } from '@/lib/terminal';

// Публичный поток Bybit напрямую из браузера — без нагрузки на наш сервер.
// bytick — запасной адрес Bybit: в некоторых сетях stream.bybit.com не открывается.
const URLS = ['wss://stream.bybit.com/v5/public/linear', 'wss://stream.bytick.com/v5/public/linear'];

/** Живая свеча Bybit (USDT-перп) по монете и ТФ; status — есть ли поток. */
export function useBybitKline(symbol: string, timeframe: string, onBar: (c: Candle) => void) {
  const [status, setStatus] = useState<'connecting' | 'live' | 'down'>('connecting');
  const onBarRef = useRef(onBar);
  onBarRef.current = onBar;

  useEffect(() => {
    if (!symbol) return;
    let ws: WebSocket | null = null;
    let ping: ReturnType<typeof setInterval> | null = null;
    let retry: ReturnType<typeof setTimeout> | null = null;
    let urlIdx = 0;
    let attempts = 0;
    let closed = false;

    const connect = () => {
      setStatus('connecting');
      const sock = new WebSocket(URLS[urlIdx]);
      ws = sock;
      let opened = false;
      sock.onopen = () => {
        opened = true;
        attempts = 0;
        sock.send(JSON.stringify({ op: 'subscribe', args: [`kline.${timeframe}.${symbol}`] }));
        ping = setInterval(() => sock.readyState === 1 && sock.send(JSON.stringify({ op: 'ping' })), 20_000);
        setStatus('live');
      };
      sock.onmessage = ev => {
        const msg = JSON.parse(ev.data);
        if (!msg.topic?.startsWith('kline.') || !Array.isArray(msg.data)) return;
        for (const k of msg.data) {
          onBarRef.current({
            time: Math.floor(Number(k.start) / 1000), open: Number(k.open), high: Number(k.high),
            low: Number(k.low), close: Number(k.close), volume: Number(k.volume),
          });
        }
      };
      sock.onclose = () => {
        if (ping) clearInterval(ping);
        if (closed) return;
        setStatus('down');
        if (!opened) urlIdx = (urlIdx + 1) % URLS.length;  // адрес не открылся — пробуем другой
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
  }, [symbol, timeframe]);

  return status;
}
