import { api } from './api';

export type Side = 'LONG' | 'SHORT';

export type Exchange = 'bybit' | 'cryptorg' | 'bitget';

export const EXCHANGE_NAME: Record<Exchange, string> = { bybit: 'Bybit', cryptorg: 'Cryptorg', bitget: 'Bitget' };

export interface ExchangeAccountPayload { exchange: 'bitget'; name: string; api_key: string; api_secret: string; passphrase: string }

export interface Capabilities { limit: boolean; cancel: boolean; amend: boolean; partial_close: boolean }

export interface TerminalAccount {
  id: number; name: string; exchange: Exchange; testnet: boolean; capabilities: Capabilities; warning: string | null;
}

/** Аккаунт в одной строке: у Bybit и Cryptorg свои id */
export interface AccountRef { exchange: Exchange; id: number }
export const accountKey = (a: AccountRef) => `${a.exchange}:${a.id}`;

export interface TerminalPosition {
  symbol: string; side: Side; size: number; avg_price: number; mark_price: number; value_usdt: number;
  unrealized_pnl: number; leverage: string | null; liq_price: number | null;
  stop_loss: number | null; take_profit: number | null; opened_at_ms: number | null;
  bot: { bot_id: number; name: string } | null;
}

export interface TerminalOrder {
  order_id: string; client_id: string | null; symbol: string; side: 'Buy' | 'Sell'; position_side: Side;
  type: string; price: number | null; qty: number | null; filled_qty: number | null;
  trigger_price: number | null; reduce_only: boolean; kind: string | null;
  stop_loss: number | null; take_profit: number | null; status: string; created_ms: number | null;
}

export interface TerminalState {
  account: { id: number; name: string; exchange: Exchange; testnet: boolean };
  balance: { equity: number | null; wallet: number | null; available: number | null;
    unrealized_pnl: number | null; margin: number | null } | null;
  balance_error: string | null;
  positions: TerminalPosition[];
  orders: TerminalOrder[];
  orders_error: string | null;
  bot_managed: { symbol: string; side: Side; bot_id: number; name: string }[];
}

export interface Candle { time: number; open: number; high: number; low: number; close: number; volume: number }

export interface IndicatorLine {
  key: string; name: string; pane: string; color: string | null; style: string;
  points: { time: number; value: number }[];
}

/** Крупная сделка Bybit: time — открытие свечи (с), price — средняя цена заявки */
export interface BigTrade { time: number; price: number; usd: number; buy: boolean }

export interface CandlesResponse {
  symbol: string; timeframe: string; candles: Candle[]; indicators: IndicatorLine[]; big_trades?: BigTrade[];
}

export interface OrderPayload {
  symbol: string; side: Side; order_type: 'market' | 'limit'; amount_usdt: number; leverage: number;
  price?: number; stop_loss?: number; take_profit?: number; client_id: string;
}

const base = (a: AccountRef) => `/api/terminal/${a.exchange}/${a.id}`;

export const terminalApi = {
  accounts: () => api.get<TerminalAccount[]>('/api/terminal/accounts'),
  addAccount: (body: ExchangeAccountPayload) =>
    api.post<{ id: number; name: string; exchange: Exchange; equity: number | null }>('/api/terminal/accounts', body),
  deleteAccount: (a: AccountRef) => api.delete(`/api/terminal/accounts/${a.exchange}/${a.id}`),
  state: (a: AccountRef) => api.get<TerminalState>(`${base(a)}/state`),
  candles: (p: { symbol: string; timeframe: string; bars?: number; indicators?: string; source?: 'bybit' | 'bitget' }) =>
    api.get<CandlesResponse>('/api/terminal/candles', { params: p }),
  indicators: () => api.get<Record<string, string>>('/api/terminal/indicators'),
  screener: () => api.get<ScreenerResponse>('/api/terminal/screener'),
  symbols: (exchange: 'bybit' | 'bitget') => api.get<SymbolsResponse>('/api/terminal/symbols', { params: { exchange } }),
  favorites: () => api.get<{ symbols: string[] }>('/api/terminal/favorites'),
  saveFavorites: (symbols: string[]) => api.put<{ symbols: string[] }>('/api/terminal/favorites', { symbols }),
  place: (a: AccountRef, body: OrderPayload) => api.post(`${base(a)}/orders`, body),
  cancel: (a: AccountRef, orderId: string, symbol: string) => api.post(`${base(a)}/orders/${orderId}/cancel`, { symbol }),
  amend: (a: AccountRef, orderId: string, symbol: string, price: number) =>
    api.post(`${base(a)}/orders/${orderId}/amend`, { symbol, price }),
  stops: (a: AccountRef, body: { symbol: string; side: Side; stop_loss?: number | null; take_profit?: number | null }) =>
    api.post(`${base(a)}/positions/stops`, body),
  close: (a: AccountRef, body: { symbol: string; side: Side; fraction: number; price?: number }) => api.post(`${base(a)}/positions/close`, body),
};

export interface ClosedTrade {
  symbol: string; side: Side; qty: number; entry_price: number; exit_price: number; value_usdt: number;
  pnl: number; leverage: string | null; closed_at_ms: number;
}

export interface HistoryResponse { days: number; closed: ClosedTrade[]; total_pnl: number; wins: number; count: number }

export interface JournalRow {
  id: number; time: string | null; exchange: Exchange; account_id: number; account_name: string | null;
  action: 'place' | 'cancel' | 'amend' | 'stops' | 'close'; symbol: string | null; side: Side | null;
  order_type: string | null; amount_usdt: number | null; price: number | null; leverage: number | null;
  stop_loss: number | null; take_profit: number | null; fraction: number | null; order_id: string | null;
  success: boolean; error: string | null; qty: string | number | null;
}

/** Исполнение с биржи: где купили и где продали (и ручные, и ботов). action: null — биржа не сказала */
export interface Fill { time_ms: number; price: number; qty: number; side: 'buy' | 'sell'; action: 'open' | 'close' | null }
export interface FillsResponse { symbol: string; days: number; fills: Fill[] }

export const terminalHistoryApi = {
  fills: (a: AccountRef, symbol: string, days: number) =>
    api.get<FillsResponse>(`${base(a)}/fills`, { params: { symbol, days } }),
  history: (a: AccountRef, days: number) => api.get<HistoryResponse>(`${base(a)}/history`, { params: { days } }),
  journal: (a: AccountRef, limit = 100) =>
    api.get<JournalRow[]>('/api/terminal/journal', { params: { exchange: a.exchange, account_id: a.id, limit } }),
};

export interface ScreenerRow {
  symbol: string; last_price: number; avg_candle_pct: number; atr_pct: number | null; change_24h_pct: number;
  high_24h: number; low_24h: number; range_pct: number | null; turnover_24h: number; turnover_1h: number | null;
  vol_1h_pct: number | null; open_interest: number; funding_rate: number;
  regime: 'PUMPING' | 'DUMPING' | 'TURNING' | 'COOLING' | null; volatile: boolean;
}
export interface SymbolRow { symbol: string; base: string; last_price: number | null; change_24h_pct: number | null; turnover_24h: number | null }
export interface SymbolsResponse { exchange: 'bybit' | 'bitget'; symbols: SymbolRow[]; stale: boolean; error?: string }
export interface ScreenerResponse { scanned_at_ms: number | null; rows: ScreenerRow[]; universe?: number; error?: string; stale?: boolean; refreshing?: boolean }

/** Текст ошибки из ответа API */
export function apiError(e: unknown): string {
  const r = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof r === 'string') return r;
  if (Array.isArray(r)) return r.map((x: { msg?: string }) => x.msg).join('; ');
  return (e as Error)?.message ?? 'ошибка';
}

/** Число цены без хвоста нулей, с точностью под величину цены */
export function fmtPrice(p: number | null | undefined): string {
  if (p === null || p === undefined || !isFinite(p)) return '—';
  const d = p >= 1000 ? 2 : p >= 10 ? 3 : p >= 1 ? 4 : p >= 0.01 ? 5 : 8;
  return Number(p.toFixed(d)).toString();
}

export const fmtUsd = (v: number | null | undefined, sign = false) =>
  v === null || v === undefined ? '—' : `${sign && v > 0 ? '+' : ''}${v.toFixed(2)}`;
