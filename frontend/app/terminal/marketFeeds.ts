// Публичные потоки бирж напрямую из браузера — без нагрузки на наш сервер.
// Источник графика и стакана — биржа выбранного счёта: Bitget для Bitget, иначе Bybit (Cryptorg торгует на Bybit).

export type MarketSource = 'bybit' | 'bitget';

export interface LevelDelta { price: number; size: number }
export interface BookMsg { snapshot: boolean; bids: LevelDelta[]; asks: LevelDelta[]; ts: number }
export interface BarMsg { time: number; open: number; high: number; low: number; close: number; volume: number }

export interface Feed {
  urls: string[];
  pingMs: number;
  ping: string;
  klineSub: (symbol: string, tf: string) => string;
  bookSub: (symbol: string) => string;
  parseKline: (msg: unknown) => BarMsg[] | null;
  parseBook: (msg: unknown) => BookMsg | null;
}

const rows = (r: [string, string][] | undefined): LevelDelta[] =>
  (r ?? []).map(([p, s]) => ({ price: Number(p), size: Number(s) }));

const BYBIT: Feed = {
  // bytick — запасной адрес Bybit: в некоторых сетях stream.bybit.com не открывается
  urls: ['wss://stream.bybit.com/v5/public/linear', 'wss://stream.bytick.com/v5/public/linear'],
  pingMs: 20_000,
  ping: JSON.stringify({ op: 'ping' }),
  klineSub: (s, tf) => JSON.stringify({ op: 'subscribe', args: [`kline.${tf}.${s}`] }),
  bookSub: s => JSON.stringify({ op: 'subscribe', args: [`orderbook.50.${s}`] }),
  parseKline: (m: any) => {
    if (!m?.topic?.startsWith('kline.') || !Array.isArray(m.data)) return null;
    return m.data.map((k: any) => ({
      time: Math.floor(Number(k.start) / 1000), open: Number(k.open), high: Number(k.high),
      low: Number(k.low), close: Number(k.close), volume: Number(k.volume),
    }));
  },
  parseBook: (m: any) => {
    if (!m?.topic?.startsWith('orderbook.') || !m.data) return null;
    return { snapshot: m.type === 'snapshot', bids: rows(m.data.b), asks: rows(m.data.a), ts: Number(m.ts) };
  },
};

const BITGET_TF: Record<string, string> = {
  '1': '1m', '3': '3m', '5': '5m', '15': '15m', '30': '30m', '60': '1H', '120': '2H', '240': '4H', D: '1D',
};
const bitgetArg = (channel: string, s: string) =>
  JSON.stringify({ op: 'subscribe', args: [{ instType: 'USDT-FUTURES', channel, instId: s }] });

const BITGET: Feed = {
  urls: ['wss://ws.bitget.com/v2/ws/public'],
  pingMs: 25_000,  // Bitget закрывает соединение без ping за 2 минуты; ответ — строка pong
  ping: 'ping',
  klineSub: (s, tf) => bitgetArg(`candle${BITGET_TF[tf] ?? '15m'}`, s),
  bookSub: s => bitgetArg('books', s),
  parseKline: (m: any) => {
    if (!m?.arg?.channel?.startsWith('candle') || !Array.isArray(m.data)) return null;
    return m.data.map((k: string[]) => ({
      time: Math.floor(Number(k[0]) / 1000), open: Number(k[1]), high: Number(k[2]),
      low: Number(k[3]), close: Number(k[4]), volume: Number(k[5]),
    }));
  },
  parseBook: (m: any) => {
    if (m?.arg?.channel !== 'books' || !Array.isArray(m.data) || !m.data[0]) return null;
    const d = m.data[0];
    return { snapshot: m.action === 'snapshot', bids: rows(d.bids), asks: rows(d.asks), ts: Number(d.ts) };
  },
};

export const FEEDS: Record<MarketSource, Feed> = { bybit: BYBIT, bitget: BITGET };

/** JSON из сообщения потока; служебные строки (pong) — null */
export function parseWs(data: unknown): unknown {
  if (typeof data !== 'string' || data[0] !== '{') return null;
  try { return JSON.parse(data); } catch { return null; }
}
