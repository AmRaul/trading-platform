'use client';

import { useEffect, useRef } from 'react';

const TF: Record<string, string> = { '1': '1', '3': '3', '5': '5', '15': '15', '30': '30', '60': '60', '120': '120', '240': '240', D: 'D' };

declare global {
  interface Window { TradingView?: { widget: new (o: Record<string, unknown>) => unknown } }
}

/** Бесплатный виджет TradingView (без договора): их индикаторы и рисование, но без наших ордеров и ботов. */
export default function TradingViewWidget({ symbol, timeframe }: { symbol: string; timeframe: string }) {
  const box = useRef<HTMLDivElement>(null);
  const id = `tv_${symbol}_${timeframe}`;

  useEffect(() => {
    let cancelled = false;
    const mount = () => {
      if (cancelled || !box.current || !window.TradingView) return;
      box.current.innerHTML = `<div id="${id}" style="height:100%"></div>`;
      new window.TradingView.widget({
        container_id: id, symbol: `BYBIT:${symbol}.P`, interval: TF[timeframe] ?? '15', theme: 'dark',
        locale: 'ru', timezone: 'Etc/UTC', autosize: true, style: '1', allow_symbol_change: true,
        hide_side_toolbar: false, withdateranges: true,
      });
    };
    if (window.TradingView) mount();
    else {
      let s = document.getElementById('tv-js') as HTMLScriptElement | null;
      if (!s) {
        s = document.createElement('script');
        s.id = 'tv-js';
        s.src = 'https://s3.tradingview.com/tv.js';
        s.async = true;
        document.head.appendChild(s);
      }
      s.addEventListener('load', mount);
    }
    return () => { cancelled = true; };
  }, [symbol, timeframe, id]);

  return <div ref={box} className="w-full h-full min-h-[420px]" />;
}
