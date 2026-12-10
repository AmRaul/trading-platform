import { api } from './api';

export type Side = 'LONG' | 'SHORT';

export interface TerminalAccount { id: number; name: string; exchange: 'bybit'; testnet: boolean }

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
  account: { id: number; name: string; testnet: boolean };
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

export interface CandlesResponse { symbol: string; timeframe: string; candles: Candle[]; indicators: IndicatorLine[] }

export interface OrderPayload {
  symbol: string; side: Side; order_type: 'market' | 'limit'; amount_usdt: number; leverage: number;
  price?: number; stop_loss?: number; take_profit?: number; client_id: string;
}

export const terminalApi = {
  accounts: () => api.get<TerminalAccount[]>('/api/terminal/accounts'),
  state: (accountId: number) => api.get<TerminalState>(`/api/terminal/${accountId}/state`),
  candles: (p: { symbol: string; timeframe: string; bars?: number; indicators?: string }) =>
    api.get<CandlesResponse>('/api/terminal/candles', { params: p }),
  indicators: () => api.get<Record<string, string>>('/api/terminal/indicators'),
  place: (accountId: number, body: OrderPayload) => api.post(`/api/terminal/${accountId}/orders`, body),
  cancel: (accountId: number, orderId: string, symbol: string) =>
    api.post(`/api/terminal/${accountId}/orders/${orderId}/cancel`, { symbol }),
  amend: (accountId: number, orderId: string, symbol: string, price: number) =>
    api.post(`/api/terminal/${accountId}/orders/${orderId}/amend`, { symbol, price }),
  stops: (accountId: number, body: { symbol: string; side: Side; stop_loss?: number | null; take_profit?: number | null }) =>
    api.post(`/api/terminal/${accountId}/positions/stops`, body),
  close: (accountId: number, body: { symbol: string; side: Side; fraction: number }) =>
    api.post(`/api/terminal/${accountId}/positions/close`, body),
};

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
