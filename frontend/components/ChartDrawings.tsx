'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import type { IChartApi, ISeriesApi, Logical } from 'lightweight-charts';
import { Eraser, Ruler, X } from 'lucide-react';

/**
 * Линейка и сетка Фибоначчи поверх графика lightweight-charts.
 * Точки хранятся как (время бара, цена) — рисунок переживает обновление данных и прокрутку.
 * Сетки Фибоначчи сохраняются в localStorage по storageKey (обычно — монета).
 */

type Pt = { time: number; price: number };
type Fib = { a: Pt; b: Pt };
type Tool = 'none' | 'ruler' | 'fib';

const FIB_LEVELS = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1];
const FIB_COLORS = ['#9ca3af', '#f87171', '#fb923c', '#facc15', '#4ade80', '#38bdf8', '#9ca3af'];

interface Props {
  chart: IChartApi | null;
  series: ISeriesApi<'Candlestick'> | null;
  /** Время открытия баров по возрастанию, секунды */
  times: number[];
  tfSec: number;
  storageKey: string;
  /** Shift+клик начинает линейку (в терминале Shift+клик занят — цена в панель ордера) */
  shiftRuler?: boolean;
  /** Выбран инструмент линейки или Фибоначчи — свой инструмент графика стоит выключить */
  onActivate?: () => void;
}

/** Индекс бара по времени; за пределами данных — продолжаем шагом таймфрейма */
function timeToIndex(times: number[], tfSec: number, t: number): number {
  if (!times.length) return 0;
  if (t <= times[0]) return (t - times[0]) / tfSec;
  const last = times.length - 1;
  if (t >= times[last]) return last + (t - times[last]) / tfSec;
  let lo = 0, hi = last;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (times[mid] <= t) lo = mid; else hi = mid - 1;
  }
  return lo;
}

function indexToTime(times: number[], tfSec: number, i: number): number {
  if (!times.length) return 0;
  const last = times.length - 1;
  if (i < 0) return times[0] + i * tfSec;
  if (i > last) return times[last] + (i - last) * tfSec;
  return times[i];
}

const fmt = (p: number) => (p >= 100 ? p.toFixed(2) : p >= 1 ? p.toFixed(4) : p.toPrecision(5));

function duration(sec: number) {
  const m = Math.round(Math.abs(sec) / 60);
  if (m < 60) return `${m} мин`;
  const h = m / 60;
  if (h < 48) return `${+h.toFixed(1)} ч`;
  return `${+(h / 24).toFixed(1)} д`;
}

export default function ChartDrawings({ chart, series, times, tfSec, storageKey, shiftRuler = true, onActivate }: Props) {
  const [tool, setTool] = useState<Tool>('none');
  const [start, setStart] = useState<Pt | null>(null);   // первая точка рисуемой фигуры
  const [hover, setHover] = useState<Pt | null>(null);   // курсор, пока фигура не закончена
  const [ruler, setRuler] = useState<{ a: Pt; b: Pt } | null>(null);
  const [fibs, setFibs] = useState<Fib[]>([]);
  const [, setTick] = useState(0);
  const box = useRef<HTMLDivElement>(null);

  // сетки Фибоначчи этой монеты
  useEffect(() => {
    try {
      setFibs(JSON.parse(localStorage.getItem(`chart-fibs:${storageKey}`) || '[]'));
    } catch { setFibs([]); }
    setRuler(null); setStart(null);
  }, [storageKey]);
  const saveFibs = useCallback((next: Fib[]) => {
    setFibs(next);
    localStorage.setItem(`chart-fibs:${storageKey}`, JSON.stringify(next));
  }, [storageKey]);

  // точка графика по координатам мыши внутри области графика
  const toPt = useCallback((px: number, py: number): Pt | null => {
    if (!chart || !series) return null;
    const logical = chart.timeScale().coordinateToLogical(px);
    const price = series.coordinateToPrice(py);
    if (logical === null || price === null) return null;
    return { time: indexToTime(times, tfSec, Math.round(logical)), price };
  }, [chart, series, times, tfSec]);

  // Клики слушаем сами (у графика клик теряется, если два клика быстрее 0,5 с — он ждёт двойной).
  // Перетаскивание графика кликом не считается: сдвиг мыши больше 4 px.
  const state = useRef({ tool, start, ruler, fibs });
  state.current = { tool, start, ruler, fibs };
  useEffect(() => {
    const host = box.current?.parentElement;
    if (!host || !chart) return;
    let down: { x: number; y: number } | null = null;
    const local = (e: PointerEvent) => {
      const r = host.getBoundingClientRect();
      return { x: e.clientX - r.left, y: e.clientY - r.top };
    };
    const inPane = (x: number, y: number) =>
      x >= 0 && y >= 0 && x <= host.clientWidth - chart.priceScale('right').width()
      && y <= host.clientHeight - chart.timeScale().height();
    const onDown = (e: PointerEvent) => { if (e.button === 0) down = local(e); };
    const onUp = (e: PointerEvent) => {
      const u = local(e);
      if (!down || Math.hypot(u.x - down.x, u.y - down.y) > 4 || !inPane(u.x, u.y)) { down = null; return; }
      down = null;
      if ((e.target as HTMLElement).closest('button')) return;
      const pt = toPt(u.x, u.y);
      if (!pt) return;
      const { tool: t, start: s, ruler: r, fibs: f } = state.current;
      const active: Tool = t === 'none' && e.shiftKey && shiftRuler ? 'ruler' : t;
      if (active === 'none') {
        if (r) setRuler(null);   // простой клик по графику убирает линейку
        return;
      }
      if (!s) {
        if (active !== t) setTool(active);
        setStart(pt); setHover(pt);
        if (active === 'ruler') setRuler(null);
        return;
      }
      if (active === 'ruler') setRuler({ a: s, b: pt });
      else saveFibs([...f, { a: s, b: pt }]);
      setStart(null); setHover(null); setTool('none');
    };
    const onMove = (e: PointerEvent) => {
      if (!state.current.start) return;
      const m = local(e);
      const pt = toPt(m.x, m.y);
      if (pt) setHover(pt);
    };
    host.addEventListener('pointerdown', onDown, true);
    host.addEventListener('pointerup', onUp, true);
    host.addEventListener('pointermove', onMove, true);
    return () => {
      host.removeEventListener('pointerdown', onDown, true);
      host.removeEventListener('pointerup', onUp, true);
      host.removeEventListener('pointermove', onMove, true);
    };
  }, [chart, toPt, saveFibs, shiftRuler]);

  // перерисовка при прокрутке, масштабе по цене и размере: следим за координатами раз в кадр
  useEffect(() => {
    if (!chart || !series) return;
    let raf = 0, last = '';
    const loop = () => {
      const r = chart.timeScale().getVisibleLogicalRange();
      const ref = series.coordinateToPrice(0);
      const sig = `${r?.from},${r?.to},${ref},${box.current?.clientWidth},${box.current?.clientHeight}`;
      if (sig !== last) { last = sig; setTick(t => t + 1); }
      raf = requestAnimationFrame(loop);
    };
    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
  }, [chart, series]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { setStart(null); setHover(null); setTool('none'); setRuler(null); }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const x = (t: number) => (chart ? chart.timeScale().logicalToCoordinate(timeToIndex(times, tfSec, t) as Logical) : null);
  const y = (p: number) => (series ? series.priceToCoordinate(p) : null);
  const width = box.current?.clientWidth ?? 0;
  const priceAxis = chart ? chart.priceScale('right').width() : 0;

  const rulerShape = (a: Pt, b: Pt, live: boolean) => {
    const xa = x(a.time), xb = x(b.time), ya = y(a.price), yb = y(b.price);
    if (xa === null || xb === null || ya === null || yb === null) return null;
    const up = b.price >= a.price;
    const color = up ? '#22c55e' : '#ef4444';
    const bars = Math.round(timeToIndex(times, tfSec, b.time) - timeToIndex(times, tfSec, a.time));
    const pct = ((b.price - a.price) / a.price) * 100;
    const lx = Math.min(Math.max(xb + 8, 4), width - priceAxis - 190);
    const ly = Math.max(yb + (up ? -46 : 8), 4);
    return (
      <g key={live ? 'ruler-live' : 'ruler'}>
        <rect x={Math.min(xa, xb)} y={Math.min(ya, yb)} width={Math.abs(xb - xa)} height={Math.abs(yb - ya)}
          fill={color} fillOpacity={0.12} stroke={color} strokeOpacity={0.6} />
        <line x1={xa} y1={ya} x2={xb} y2={yb} stroke={color} strokeDasharray="4 3" />
        <foreignObject x={lx} y={ly} width={186} height={40}>
          <div className="rounded bg-gray-900/95 border px-2 py-0.5 text-[11px] leading-4 text-white tabular-nums"
            style={{ borderColor: color }}>
            <div style={{ color }}>{up ? '+' : ''}{fmt(b.price - a.price)} ({up ? '+' : ''}{pct.toFixed(2)}%)</div>
            <div className="text-gray-300">{bars} бар · {duration(b.time - a.time)}</div>
          </div>
        </foreignObject>
      </g>
    );
  };

  const fibShape = (f: Fib, i: number | null) => {
    const xa = x(f.a.time), xb = x(f.b.time);
    if (xa === null || xb === null) return null;
    const left = Math.min(xa, xb);
    const right = width - priceAxis;
    return (
      <g key={i === null ? 'fib-live' : `fib-${i}`}>
        <line x1={xa} y1={y(f.a.price) ?? 0} x2={xb} y2={y(f.b.price) ?? 0} stroke="#9ca3af" strokeDasharray="3 3" />
        {FIB_LEVELS.map((lvl, k) => {
          // как в TradingView: 1 — первая точка, 0 — вторая
          const price = f.b.price + (f.a.price - f.b.price) * lvl;
          const yy = y(price);
          if (yy === null) return null;
          return (
            <g key={lvl}>
              <line x1={left} y1={yy} x2={right} y2={yy} stroke={FIB_COLORS[k]} strokeOpacity={0.8} />
              <text x={left + 4} y={yy - 3} fill={FIB_COLORS[k]} fontSize={10}>{lvl} ({fmt(price)})</text>
            </g>
          );
        })}
      </g>
    );
  };

  const btn = (active: boolean) =>
    `flex items-center gap-1 px-2 py-1 rounded text-xs border ${active
      ? 'bg-blue-600 border-blue-500 text-white' : 'bg-gray-800/90 border-gray-600 text-gray-300 hover:text-white'}`;

  return (
    <div ref={box} className="pointer-events-none absolute inset-0 z-10">
      <svg className="absolute inset-0 w-full h-full">
        {ruler && rulerShape(ruler.a, ruler.b, false)}
        {fibs.map((f, i) => fibShape(f, i))}
        {start && hover && (tool === 'ruler' ? rulerShape(start, hover, true) : fibShape({ a: start, b: hover }, null))}
      </svg>
      <div className="pointer-events-auto absolute left-2 top-2 flex gap-1">
        <button className={btn(tool === 'ruler')} title={shiftRuler ? 'Линейка: два клика по графику (или Shift+клик)' : 'Линейка: два клика по графику'}
          onClick={() => { setTool(tool === 'ruler' ? 'none' : 'ruler'); setStart(null); setHover(null); if (tool !== 'ruler') onActivate?.(); }}>
          <Ruler size={13} /> Линейка
        </button>
        <button className={btn(tool === 'fib')} title="Фибоначчи: клик в начале движения, клик в конце"
          onClick={() => { setTool(tool === 'fib' ? 'none' : 'fib'); setStart(null); setHover(null); if (tool !== 'fib') onActivate?.(); }}>
          Fib
        </button>
        {(fibs.length > 0 || ruler) && (
          <button className={btn(false)} title="Убрать линейку и все сетки Фибоначчи этой монеты"
            onClick={() => { saveFibs([]); setRuler(null); }}>
            <Eraser size={13} /> Очистить
          </button>
        )}
        {tool !== 'none' && (
          <span className="flex items-center gap-1 px-2 py-1 rounded text-xs bg-gray-900/90 text-gray-300">
            {start ? 'второй клик — конец' : 'клик — начало'}
            <X size={12} className="cursor-pointer" onClick={() => { setTool('none'); setStart(null); setHover(null); }} />
          </span>
        )}
      </div>
    </div>
  );
}
