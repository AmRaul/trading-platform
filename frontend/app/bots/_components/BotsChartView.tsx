'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import type {
  IChartApi, ISeriesApi, IPriceLine, SeriesMarker, Time, UTCTimestamp,
} from 'lightweight-charts';
import type { BotsChart } from '@/lib/types';
import ChartDrawings from '@/components/ChartDrawings';

/** Цвет бота по его порядку на графике */
export const BOT_COLORS = ['#38bdf8', '#f59e0b', '#a78bfa', '#f472b6', '#34d399', '#fb7185', '#facc15', '#60a5fa'];

export const LINE_COLORS: Record<string, string> = {
  st_up: '#22c55e', st_down: '#ef4444',
  trend_ema_slow: '#f8fafc', trend_ema_fast: '#e879f9',  // EMA200 белая, EMA50 фуксия
  mrc_mean: '#e5e7eb', mrc_up1: '#64748b', mrc_lo1: '#64748b', mrc_up2: '#f97316', mrc_lo2: '#22d3ee',
  donchian_entry: '#22c55e', donchian_exit: '#ef4444',
};

const EXIT_LABEL: Record<string, string> = {
  SL_HIT: 'стоп', TRAILING_STOP: 'трейл', TAKE_PROFIT: 'тейк', TP_HIT: 'тейк', MANUAL_CLOSE: 'вручную',
  EXCHANGE_CLOSED: 'биржа', SIGNAL_EXIT: 'сигнал',
};

export const exitLabel = (r: string) => EXIT_LABEL[r] ?? r;

export interface BarEvent { time: number; text: string; color: string }

/** Время события → открытие бара графика (маркеры должны стоять на барах) */
export function barTime(t: number, tfSec: number) {
  return Math.floor(t / tfSec) * tfSec;
}

export function tfSeconds(tf: string) {
  return tf === 'D' ? 86400 : Number(tf) * 60;
}

/** Все события по барам — для подсказки при наведении */
export function eventsByBar(data: BotsChart, botColor: (id: number) => string, botName: (id: number) => string) {
  const tf = tfSeconds(data.timeframe);
  const map = new Map<number, BarEvent[]>();
  const push = (t: number, e: BarEvent) => {
    const k = barTime(t, tf);
    map.set(k, [...(map.get(k) ?? []), e]);
  };
  const hhmm = (t: number) => new Date(t * 1000).toISOString().slice(11, 19);
  for (const o of data.orders) {
    push(o.time, {
      time: o.time, color: botColor(o.bot_id),
      text: `${hhmm(o.time)} ${botName(o.bot_id)}: ордер #${o.order_number} ${o.side} по ${o.price} (${o.size})`,
    });
  }
  for (const x of data.exits) {
    push(x.time, {
      time: x.time, color: x.pnl >= 0 ? '#22c55e' : '#ef4444',
      text: `${hhmm(x.time)} ${botName(x.bot_id)}: выход (${exitLabel(x.reason)}) по ${x.price}, PnL ${x.pnl.toFixed(2)} $ (${x.pnl_percent.toFixed(2)}%), ордеров ${x.total_orders}`,
    });
  }
  const seen = new Set<string>();
  for (const b of data.bots) {
    for (const s of b.overlay?.signals ?? []) {
      const key = `${b.side}-${JSON.stringify(b.signal)}-${s.time}-${s.kind}`;
      if (seen.has(key)) continue;
      seen.add(key);
      push(s.time, {
        time: s.time, color: '#eab308',
        text: `сигнал ${s.kind === 'entry' ? 'входа' : 'выхода'} ${b.side} (${s.reason}) — закрытие бара`,
      });
    }
  }
  return map;
}

interface Props {
  data: BotsChart;
  botColor: (id: number) => string;
  botName: (id: number) => string;
  onHover: (barTime: number | null) => void;
  focus: { from: number; to: number } | null;
}

export default function BotsChartView({ data, botColor, botName, onHover, focus }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const [api, setApi] = useState<{ chart: IChartApi; series: ISeriesApi<'Candlestick'> } | null>(null);
  const times = useMemo(() => data.candles.map(c => c.time), [data.candles]);
  const onHoverRef = useRef(onHover);
  onHoverRef.current = onHover;
  // Масштаб, который выбрал пользователь, переживает обновление данных раз в минуту;
  // сбрасывается только при смене монеты, ТФ или периода
  const viewRef = useRef<{ key: string; range: { from: number; to: number } | null }>({ key: '', range: null });
  const viewKey = `${data.symbol}|${data.timeframe}|${data.to - data.from > 0 ? Math.round((data.to - data.from) / 3600) : 0}`;

  useEffect(() => {
    let disposed = false;
    let chart: IChartApi | null = null;
    (async () => {
      const lc = await import('lightweight-charts');
      if (disposed || !box.current) return;
      chart = lc.createChart(box.current, {
        layout: { background: { color: '#111827' }, textColor: '#d1d5db' },
        grid: { vertLines: { color: '#1f2937' }, horzLines: { color: '#1f2937' } },
        timeScale: { timeVisible: true, secondsVisible: false, borderColor: '#374151' },
        rightPriceScale: { borderColor: '#374151' },
        crosshair: { mode: lc.CrosshairMode.Normal },
        autoSize: true,
      });
      chartRef.current = chart;
      const tf = tfSeconds(data.timeframe);
      const candles: ISeriesApi<'Candlestick'> = chart.addSeries(lc.CandlestickSeries, {
        upColor: '#16a34a', downColor: '#dc2626', borderVisible: false,
        wickUpColor: '#16a34a', wickDownColor: '#dc2626',
      });
      candles.setData(data.candles.map(c => ({ ...c, time: c.time as UTCTimestamp })));
      setApi({ chart, series: candles });

      // Индикаторы: одинаковые сигналы ботов (сторона + параметры) — одна отрисовка
      const drawn = new Set<string>();
      for (const b of data.bots) {
        if (!b.overlay) continue;
        const key = `${b.side}-${JSON.stringify(b.signal)}`;
        if (drawn.has(key)) continue;
        drawn.add(key);
        // Supertrend — одна линия с цветом по направлению (две отдельные соединялись бы через разрывы)
        const up = b.overlay.lines.find(l => l.id === 'st_up');
        const dn = b.overlay.lines.find(l => l.id === 'st_down');
        if (up || dn) {
          const pts = [
            ...(up?.points ?? []).map(p => ({ time: p.time as UTCTimestamp, value: p.value, color: LINE_COLORS.st_up })),
            ...(dn?.points ?? []).map(p => ({ time: p.time as UTCTimestamp, value: p.value, color: LINE_COLORS.st_down })),
          ].sort((a, c) => a.time - c.time);
          const st = chart.addSeries(lc.LineSeries, {
            lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false,
          });
          st.setData(pts);
        }
        for (const line of b.overlay.lines) {
          if (!line.points.length || line.id.startsWith('st_')) continue;
          const s = chart.addSeries(lc.LineSeries, {
            color: LINE_COLORS[line.id] ?? '#9ca3af',
            lineWidth: line.id === 'trend_ema_slow' ? 2 : 1,
            lineType: line.style === 'step' ? lc.LineType.WithSteps : lc.LineType.Simple,
            lineStyle: line.id === 'mrc_up1' || line.id === 'mrc_lo1' ? lc.LineStyle.Dotted : lc.LineStyle.Solid,
            priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false,
          });
          s.setData(line.points.map(p => ({ time: p.time as UTCTimestamp, value: p.value })));
        }
      }

      const markers: SeriesMarker<Time>[] = [];
      const sigSeen = new Set<string>();
      for (const b of data.bots) {
        for (const s of b.overlay?.signals ?? []) {
          const key = `${b.side}-${JSON.stringify(b.signal)}-${s.time}-${s.kind}`;
          if (sigSeen.has(key)) continue;
          sigSeen.add(key);
          const below = (s.kind === 'entry') === (b.side === 'LONG');
          markers.push({
            time: s.time as UTCTimestamp, position: below ? 'belowBar' : 'aboveBar',
            shape: 'circle', color: '#eab308', size: 0.6, text: s.kind === 'entry' ? 'S' : 'X',
          });
        }
      }
      for (const o of data.orders) {
        const buy = o.side.toUpperCase() === 'BUY';
        markers.push({
          time: barTime(o.time, tf) as UTCTimestamp, position: 'atPriceMiddle', price: o.price,
          shape: buy ? 'arrowUp' : 'arrowDown', color: botColor(o.bot_id), text: `#${o.order_number}`,
        });
      }
      for (const x of data.exits) {
        markers.push({
          time: barTime(x.time, tf) as UTCTimestamp, position: 'atPriceMiddle', price: x.price,
          shape: 'square', color: x.pnl >= 0 ? '#22c55e' : '#ef4444',
          text: `${exitLabel(x.reason)} ${x.pnl >= 0 ? '+' : ''}${x.pnl.toFixed(1)}$`,
        });
      }
      markers.sort((a, b) => (a.time as number) - (b.time as number));
      lc.createSeriesMarkers(candles, markers);

      const priceLines: IPriceLine[] = [];
      for (const p of data.open_positions) {
        if (p.average_price) {
          priceLines.push(candles.createPriceLine({
            price: p.average_price, color: botColor(p.bot_id), lineStyle: lc.LineStyle.Dashed, lineWidth: 1,
            axisLabelVisible: true, title: `${botName(p.bot_id)} средняя`,
          }));
        }
        if (p.current_sl) {
          priceLines.push(candles.createPriceLine({
            price: p.current_sl, color: '#ef4444', lineStyle: lc.LineStyle.Dashed, lineWidth: 1,
            axisLabelVisible: true, title: `${botName(p.bot_id)} стоп`,
          }));
        }
        if (p.take_profit) {
          priceLines.push(candles.createPriceLine({
            price: p.take_profit, color: '#22c55e', lineStyle: lc.LineStyle.Dashed, lineWidth: 1,
            axisLabelVisible: true, title: `${botName(p.bot_id)} тейк`,
          }));
        }
        if (p.trailing_from) {
          priceLines.push(candles.createPriceLine({
            price: p.trailing_from, color: '#f59e0b', lineStyle: lc.LineStyle.Dotted, lineWidth: 1,
            axisLabelVisible: true, title: 'трейлинг отсюда',
          }));
        }
        for (const o of p.planned_orders ?? []) {
          priceLines.push(candles.createPriceLine({
            price: o.price, color: botColor(p.bot_id), lineStyle: lc.LineStyle.Dotted, lineWidth: 1,
            axisLabelVisible: true, title: `ордер #${o.number} $${o.size_usdt}`,
          }));
        }
      }

      chart.subscribeCrosshairMove(param => {
        onHoverRef.current(param.time === undefined ? null : (param.time as number));
      });
      const saved = viewRef.current;
      if (saved.key === viewKey && saved.range) {
        chart.timeScale().setVisibleRange({ from: saved.range.from as UTCTimestamp, to: saved.range.to as UTCTimestamp });
      } else {
        chart.timeScale().fitContent();
      }
    })();
    return () => {
      disposed = true;
      if (chart) {  // график ещё не успел создаться — сохранённый масштаб не трогаем
        const r = chart.timeScale().getVisibleRange();
        viewRef.current = { key: viewKey, range: r ? { from: r.from as number, to: r.to as number } : null };
      }
      setApi(null);
      chart?.remove();
      chartRef.current = null;
    };
  }, [data, botColor, botName, viewKey]);

  // Переход к сделке из таблицы
  useEffect(() => {
    if (!focus || !chartRef.current) return;
    chartRef.current.timeScale().setVisibleRange({ from: focus.from as UTCTimestamp, to: focus.to as UTCTimestamp });
  }, [focus]);

  return (
    <div className="relative">
      <div ref={box} className="w-full h-[560px] rounded border border-gray-700" />
      <ChartDrawings chart={api?.chart ?? null} series={api?.series ?? null} times={times}
        tfSec={tfSeconds(data.timeframe)} storageKey={data.symbol} />
    </div>
  );
}
