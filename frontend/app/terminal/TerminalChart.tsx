'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import ChartDrawings from '@/components/ChartDrawings';
import type { IChartApi, IPriceLine, ISeriesApi, ISeriesMarkersPluginApi, SeriesMarker, Time, UTCTimestamp } from 'lightweight-charts';
import type { BigTrade, Candle, CandlesResponse, Fill } from '@/lib/terminal';

export interface ChartLine {
  id: string;
  price: number;
  color: string;
  title: string;
  style?: 'solid' | 'dashed' | 'dotted';
  /** перетаскивается мышью; отпускание → onLineDrop (позиции, ордера) */
  draggable?: boolean;
}

interface Props {
  data: CandlesResponse;
  live: Candle | null;
  lines: ChartLine[];
  /** Исполнения по монете — стрелки на свечах: где купили, где продали */
  fills?: Fill[];
  drawings: number[];
  tool: 'none' | 'hline';
  onAddDrawing: (price: number) => void;
  onRemoveDrawing: (index: number) => void;
  onMoveDrawing: (index: number, price: number) => void;
  /** true — изменение принято (подтверждено и отправлено); false — линия вернётся назад */
  onLineDrop: (id: string, price: number) => Promise<boolean>;
  /** Двойной клик или Shift+клик — цена в панель ордера */
  onPickPrice: (price: number) => void;
  /** Включили линейку или Фибоначчи — горизонтальную линию выключить */
  onDrawingTool?: () => void;
}

const PALETTE = ['#38bdf8', '#f59e0b', '#a78bfa', '#f472b6', '#34d399', '#facc15', '#fb7185', '#60a5fa'];
const UP = '#26a69a';
const DOWN = '#ef5350';
const GRAB_PX = 6;

type Bar = { open: number; high: number; low: number; close: number; volume?: number };

/** Объём коротко: 1 234 567 → 1.23M */
function compact(v: number) {
  const a = Math.abs(v);
  return a >= 1e9 ? `${(v / 1e9).toFixed(2)}B` : a >= 1e6 ? `${(v / 1e6).toFixed(2)}M`
    : a >= 1e3 ? `${(v / 1e3).toFixed(2)}K` : v.toFixed(a >= 10 ? 0 : 2);
}

/** Строка над графиком: O H L C, изменение открытие→закрытие, размах свечи, объём */
function legendHtml(b: Bar | null, prec: number) {
  if (!b) return '';
  const pct = b.open ? (b.close - b.open) / b.open * 100 : 0;
  const range = b.low ? (b.high - b.low) / b.low * 100 : 0;
  const color = b.close >= b.open ? UP : DOWN;
  const n = (x: number) => `<span style="color:${color}">${x.toFixed(prec)}</span>`;
  return `O ${n(b.open)} H ${n(b.high)} L ${n(b.low)} C ${n(b.close)} `
    + `<span style="color:${color}">${pct >= 0 ? '+' : ''}${pct.toFixed(2)}%</span> `
    + `<span title="размах свечи: от минимума до максимума">↕ ${range.toFixed(2)}%</span>`
    + (b.volume !== undefined ? ` Vol ${compact(b.volume)}` : '');
}

/** Бары без значения — разрыв линии, а не прямая через пропуск (у Supertrend ↑/↓ иначе тянется диагональ) */
function withGaps(points: { time: number; value: number }[], candles: { time: number }[]) {
  const byTime = new Map(points.map(p => [p.time, p.value]));
  const first = points.length ? points[0].time : Infinity;
  return candles.filter(c => c.time >= first).map(c => {
    const v = byTime.get(c.time);
    return v === undefined ? { time: c.time as UTCTimestamp } : { time: c.time as UTCTimestamp, value: v };
  });
}

/** Исполнения → метки как на Bybit: стрелка остриём в цену исполнения, B — покупка, S — продажа.
 *  Несколько в одной свече одной стороны — одна метка по средней цене. */
export function fillMarkers(fills: Fill[], times: number[]): SeriesMarker<Time>[] {
  if (!times.length) return [];
  const groups = new Map<string, { time: number; side: Fill['side']; qty: number; value: number }>();
  for (const f of fills) {
    const t = Math.floor(f.time_ms / 1000);
    if (t < times[0]) continue;
    let lo = 0, hi = times.length - 1;   // последняя свеча, начавшаяся не позже исполнения
    while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (times[mid] <= t) lo = mid; else hi = mid - 1; }
    const key = `${times[lo]}|${f.side}`;
    const g = groups.get(key) ?? { time: times[lo], side: f.side, qty: 0, value: 0 };
    g.qty += f.qty; g.value += f.qty * f.price;
    groups.set(key, g);
  }
  return Array.from(groups.values()).filter(g => g.qty > 0).sort((a, b) => a.time - b.time).map(g => {
    const buy = g.side === 'buy';
    return {
      time: g.time as UTCTimestamp, price: g.value / g.qty,
      // остриё — в цену: стрелка вверх — под ценой, вниз — над ней; буква — с другой стороны
      position: buy ? 'atPriceBottom' : 'atPriceTop', shape: buy ? 'arrowUp' : 'arrowDown',
      color: buy ? UP : DOWN, text: buy ? 'B' : 'S', size: 1,
    } as SeriesMarker<Time>;
  });
}

/** $ коротко для метки: 450K, 1.2M */
function usd(v: number) {
  return v >= 1e6 ? `${(v / 1e6).toFixed(1)}M` : `${Math.round(v / 1e3)}K`;
}

/** Крупные сделки: кружок в цене заявки, бирюзовый — покупка по рынку, красный — продажа; размер — по сумме */
function bigMarkers(big: BigTrade[]): SeriesMarker<Time>[] {
  if (!big.length) return [];
  const min = Math.min(...big.map(b => b.usd));
  return big.map(b => ({
    time: b.time as UTCTimestamp, price: b.price, position: 'atPriceMiddle', shape: 'circle',
    color: b.buy ? 'rgba(38,166,154,.75)' : 'rgba(239,83,80,.75)',
    size: Math.min(3, 0.6 + Math.log2(b.usd / min) * 0.5), text: usd(b.usd),
  }) as SeriesMarker<Time>);
}

function precisionOf(price: number) {
  return price >= 1000 ? 2 : price >= 10 ? 3 : price >= 1 ? 4 : price >= 0.01 ? 5 : 8;
}

export default function TerminalChart(props: Props) {
  const { data, live, lines, drawings, tool } = props;
  const box = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candlesRef = useRef<ISeriesApi<'Candlestick'> | null>(null);
  const volRef = useRef<ISeriesApi<'Histogram'> | null>(null);
  const indRef = useRef<Map<string, ISeriesApi<'Line'>>>(new Map());
  const lcRef = useRef<typeof import('lightweight-charts') | null>(null);
  const priceLinesRef = useRef<{ spec: ChartLine; line: IPriceLine }[]>([]);
  const markersRef = useRef<ISeriesMarkersPluginApi<Time> | null>(null);
  const legendRef = useRef<HTMLDivElement>(null);
  const precRef = useRef(2);
  const hoverRef = useRef(false);   // курсор над свечой — строка про неё, а не про последнюю
  const propsRef = useRef(props);
  propsRef.current = props;
  const indSpec = data.indicators.map(l => `${l.key}@${l.pane}`).join(',');
  const chartKey = `${data.symbol}|${data.timeframe}|${indSpec}`;
  const ready = useRef<string>('');
  const [api, setApi] = useState<{ chart: IChartApi; series: ISeriesApi<'Candlestick'> } | null>(null);
  const times = useMemo(() => {
    const t = data.candles.map(c => c.time);
    if (live && (!t.length || live.time > t[t.length - 1])) t.push(live.time);
    return t;
  }, [data.candles, live]);
  const tfSec = data.timeframe === 'D' ? 86400 : data.timeframe === 'W' ? 604800 : Number(data.timeframe) * 60;

  // График создаётся заново только при смене монеты, ТФ или набора индикаторов — масштаб не сбрасывается
  useEffect(() => {
    let disposed = false;
    let chart: IChartApi | null = null;
    (async () => {
      const lc = await import('lightweight-charts');
      if (disposed || !box.current) return;
      lcRef.current = lc;
      chart = lc.createChart(box.current, {
        layout: { background: { color: '#0b1013' }, textColor: '#a3b3b9', fontSize: 11,
          panes: { separatorColor: '#1d292f' } },
        grid: { vertLines: { color: '#131c20' }, horzLines: { color: '#131c20' } },
        timeScale: { timeVisible: true, secondsVisible: false, borderColor: '#1d292f', rightOffset: 8 },
        rightPriceScale: { borderColor: '#1d292f' },
        crosshair: { mode: lc.CrosshairMode.Normal },
        autoSize: true,
      });
      chartRef.current = chart;
      const last = data.candles[data.candles.length - 1]?.close ?? 1;
      const prec = precisionOf(last);
      precRef.current = prec;
      const candles = chart.addSeries(lc.CandlestickSeries, {
        upColor: UP, downColor: DOWN, borderVisible: false, wickUpColor: UP, wickDownColor: DOWN,
        priceFormat: { type: 'price', precision: prec, minMove: 1 / 10 ** prec },
      });
      candlesRef.current = candles;
      markersRef.current = lc.createSeriesMarkers(candles, []);
      setApi({ chart, series: candles });
      const vol = chart.addSeries(lc.HistogramSeries, {
        priceScaleId: 'vol', priceFormat: { type: 'volume' }, lastValueVisible: false, priceLineVisible: false,
      });
      chart.priceScale('vol').applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
      volRef.current = vol;
      chart.subscribeCrosshairMove(param => {
        const b = param.time ? param.seriesData.get(candles) as Bar | undefined : undefined;
        hoverRef.current = !!b;
        const v = param.time ? (param.seriesData.get(vol) as { value?: number } | undefined)?.value : undefined;
        showLegend(b ? { ...b, volume: v } : lastBar());
      });

      const panes = Array.from(new Set(data.indicators.map(l => l.pane).filter(p => p !== 'price')));
      const map = new Map<string, ISeriesApi<'Line'>>();
      data.indicators.forEach((l, i) => {
        const paneIndex = l.pane === 'price' ? 0 : panes.indexOf(l.pane) + 1;
        const s = chart!.addSeries(lc.LineSeries, {
          color: l.color ?? PALETTE[i % PALETTE.length], lineWidth: 1,
          lineStyle: l.key.endsWith(':upband1') || l.key.endsWith(':loband1') ? lc.LineStyle.Dotted : lc.LineStyle.Solid,
          priceLineVisible: false, lastValueVisible: paneIndex > 0, crosshairMarkerVisible: false,
          title: paneIndex > 0 ? l.name : '',
          priceFormat: paneIndex > 0 ? { type: 'price', precision: 2, minMove: 0.01 }
            : { type: 'price', precision: prec, minMove: 1 / 10 ** prec },
        }, paneIndex);
        map.set(l.key, s);
      });
      chart.panes().forEach((p, i) => { if (i > 0) p.setHeight(110); });
      indRef.current = map;
      ready.current = '';
      setAll();
      chart.timeScale().scrollToRealTime();
      drawLines();
    })();
    return () => {
      disposed = true;
      setApi(null);
      chart?.remove();
      chartRef.current = null;
      candlesRef.current = null;
      volRef.current = null;
      markersRef.current = null;
      indRef.current = new Map();
      priceLinesRef.current = [];
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chartKey]);

  function lastBar(): Bar | null {
    const { data: d, live: lv } = propsRef.current;
    const last = d.candles[d.candles.length - 1] ?? null;
    return lv && (!last || lv.time >= last.time) ? lv : last;
  }

  function showLegend(b: Bar | null) {
    if (legendRef.current) legendRef.current.innerHTML = legendHtml(b, precRef.current);
  }

  function setAll() {
    const d = propsRef.current.data;
    const c = candlesRef.current;
    if (!c || !volRef.current) return;
    c.setData(d.candles.map(k => ({ ...k, time: k.time as UTCTimestamp })));
    volRef.current.setData(d.candles.map(k => ({
      time: k.time as UTCTimestamp, value: k.volume, color: k.close >= k.open ? 'rgba(38,166,154,.35)' : 'rgba(239,83,80,.35)',
    })));
    for (const l of d.indicators) {
      indRef.current.get(l.key)?.setData(withGaps(l.points, d.candles));
    }
    if (!hoverRef.current) showLegend(lastBar());
    drawFills();
  }

  function drawFills() {
    const p = propsRef.current;
    const m = [...fillMarkers(p.fills ?? [], p.data.candles.map(c => c.time)), ...bigMarkers(p.data.big_trades ?? [])];
    markersRef.current?.setMarkers(m.sort((a, b) => (a.time as number) - (b.time as number)));
  }

  useEffect(() => { drawFills(); }, [props.fills]);

  // обновление данных (раз в минуту) — без пересоздания графика
  useEffect(() => { setAll(); }, [data]);  // eslint-disable-line react-hooks/exhaustive-deps

  // живая свеча из WebSocket
  useEffect(() => {
    const c = candlesRef.current;
    if (!live || !c) return;
    const lastBar = propsRef.current.data.candles[propsRef.current.data.candles.length - 1];
    if (lastBar && live.time < lastBar.time) return;
    try {
      c.update({ ...live, time: live.time as UTCTimestamp });
      volRef.current?.update({
        time: live.time as UTCTimestamp, value: live.volume,
        color: live.close >= live.open ? 'rgba(38,166,154,.35)' : 'rgba(239,83,80,.35)',
      });
      if (!hoverRef.current) showLegend(live);
    } catch { /* бар старее последнего — пропускаем */ }
  }, [live]);

  function allLines(): ChartLine[] {
    const p = propsRef.current;
    return [
      ...p.lines,
      ...p.drawings.map((price, i) => ({
        id: `draw:${i}`, price, color: '#d6b4f5', title: '', style: 'solid' as const, draggable: true,
      })),
    ];
  }

  function drawLines() {
    const c = candlesRef.current;
    const lc = lcRef.current;
    if (!c || !lc) return;
    for (const { line } of priceLinesRef.current) c.removePriceLine(line);
    priceLinesRef.current = allLines().filter(s => isFinite(s.price) && s.price > 0).map(spec => ({
      spec,
      line: c.createPriceLine({
        price: spec.price, color: spec.color, lineWidth: spec.id.startsWith('draw:') ? 1 : 2,
        lineStyle: spec.style === 'dotted' ? lc.LineStyle.Dotted : spec.style === 'dashed' ? lc.LineStyle.Dashed
          : lc.LineStyle.Solid,
        axisLabelVisible: true, title: spec.title,
      }),
    }));
  }

  useEffect(() => { drawLines(); }, [lines, drawings]);  // eslint-disable-line react-hooks/exhaustive-deps

  // Мышь: перетаскивание линий, Shift+клик — цена в ордер, инструмент «линия», правый клик — удалить линию
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    let drag: { spec: ChartLine; line: IPriceLine; from: number } | null = null;

    const yOf = (e: MouseEvent) => e.clientY - el.getBoundingClientRect().top;
    const priceAt = (y: number) => {
      const v = candlesRef.current?.coordinateToPrice(y);
      return v === null || v === undefined ? null : Number(v);
    };
    const hit = (y: number, onlyDraggable: boolean) => {
      const c = candlesRef.current;
      if (!c) return null;
      let best: { spec: ChartLine; line: IPriceLine; d: number } | null = null;
      for (const pl of priceLinesRef.current) {
        if (onlyDraggable && !pl.spec.draggable) continue;
        const cy = c.priceToCoordinate(pl.line.options().price);
        if (cy === null) continue;
        const d = Math.abs(cy - y);
        if (d <= GRAB_PX && (!best || d < best.d)) best = { ...pl, d };
      }
      return best;
    };

    const down = (e: PointerEvent) => {
      if (e.button !== 0) return;
      const h = hit(yOf(e), true);
      if (!h) return;
      drag = { spec: h.spec, line: h.line, from: h.line.options().price };
      chartRef.current?.applyOptions({ handleScroll: false, handleScale: false });
      el.setPointerCapture(e.pointerId);
      e.preventDefault();
      e.stopPropagation();
    };
    const move = (e: PointerEvent) => {
      const y = yOf(e);
      if (drag) {
        const p = priceAt(y);
        if (p !== null && p > 0) drag.line.applyOptions({ price: p });
        return;
      }
      el.style.cursor = hit(y, true) ? 'ns-resize' : tool === 'hline' ? 'crosshair' : '';
    };
    const up = async (e: PointerEvent) => {
      if (!drag) return;
      const d = drag;
      drag = null;
      chartRef.current?.applyOptions({ handleScroll: true, handleScale: true });
      try { el.releasePointerCapture(e.pointerId); } catch { /* уже отпущен */ }
      const to = d.line.options().price;
      if (Math.abs(to - d.from) < 1e-12) return;
      if (d.spec.id.startsWith('draw:')) {
        propsRef.current.onMoveDrawing(Number(d.spec.id.slice(5)), to);
        return;
      }
      const ok = await propsRef.current.onLineDrop(d.spec.id, to);
      if (!ok) d.line.applyOptions({ price: d.from });
    };
    const click = (e: MouseEvent) => {
      const y = yOf(e);
      const p = priceAt(y);
      if (p === null || p <= 0) return;
      if (e.shiftKey) { propsRef.current.onPickPrice(p); return; }
      if (tool === 'hline' && !hit(y, true)) propsRef.current.onAddDrawing(p);
    };
    const dbl = (e: MouseEvent) => {
      const y = yOf(e);
      if (tool === 'hline' || hit(y, true)) return;
      const p = priceAt(y);
      if (p !== null && p > 0) propsRef.current.onPickPrice(p);
    };
    const context = (e: MouseEvent) => {
      const h = hit(yOf(e), true);
      if (h && h.spec.id.startsWith('draw:')) {
        e.preventDefault();
        propsRef.current.onRemoveDrawing(Number(h.spec.id.slice(5)));
      }
    };
    el.addEventListener('pointerdown', down, true);
    el.addEventListener('pointermove', move);
    el.addEventListener('pointerup', up);
    el.addEventListener('click', click);
    el.addEventListener('dblclick', dbl);
    el.addEventListener('contextmenu', context);
    return () => {
      el.removeEventListener('pointerdown', down, true);
      el.removeEventListener('pointermove', move);
      el.removeEventListener('pointerup', up);
      el.removeEventListener('click', click);
      el.removeEventListener('dblclick', dbl);
      el.removeEventListener('contextmenu', context);
    };
  }, [tool]);

  return (
    <div className="relative w-full h-full min-h-[420px]">
      <div ref={box} className="w-full h-full min-h-[420px]" />
      <div ref={legendRef} className="absolute left-2 top-[36px] z-10 pointer-events-none font-mono text-[11px] text-[#a3b3b9] whitespace-nowrap" />
      <ChartDrawings chart={api?.chart ?? null} series={api?.series ?? null} times={times} tfSec={tfSec}
        storageKey={data.symbol} shiftRuler={false} onActivate={props.onDrawingTool} />
    </div>
  );
}
