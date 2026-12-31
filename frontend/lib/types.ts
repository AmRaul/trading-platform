// Типы ответов API kandle — зеркало схем backend/app/schemas/bot.py и routes/*accounts.py.
// Меняешь схему на бэкенде — поправь и здесь.

export type Exchange = 'cryptorg' | 'bybit' | 'bitget' | 'paper';
export type Side = 'LONG' | 'SHORT';
export type BotSide = Side | 'NEUTRAL';  // NEUTRAL — straddle и корзина
export type BotType = 'pyramiding' | 'dca' | 'straddle' | 'basket';
export type BotStateName = 'IDLE' | 'WAITING' | 'SIGNAL' | 'ENTRY' | 'PYRAMIDING' | 'EXIT' | 'STRADDLE' | 'BASKET';

/** EntrySignalConfig: вход по сигналу MRC / SuperTrend с фильтром тренда */
export interface EntrySignal {
  type: 'mrc' | 'supertrend' | 'donchian';
  timeframe: string;
  st_period?: number;
  st_mult?: number;
  mrc_length?: number;
  mrc_inner_mult?: number;
  mrc_outer_mult?: number;
  mrc_gradsize?: number;
  mrc_source?: 'hlc3' | 'close' | 'ohlc4';
  entry_band: number;
  trend_ema_period: number | null;
  trend_ema_fast?: number | null;
  trend_timeframe: string;  // '60' | '240' | 'D'
  donchian_entry_days?: number;
  donchian_exit_days?: number;
  // выход: channel — минимум donchian_exit_days дней; ema — close ниже EMA(exit_ema_period) дневок
  donchian_exit_mode?: 'channel' | 'ema';
  exit_ema_period?: number;
  // стоп = atr_stop_mult × ATR дневок от входа, объём из риска risk_per_trade_usdt
  atr_stop_mult?: number | null;
  atr_period?: number;
  risk_per_trade_usdt?: number | null;
  // канал входа: daily — по дневкам; signal — по donchian_entry_days свечам сигнального ТФ
  donchian_channel?: 'daily' | 'signal';
  // фильтр для donchian: дневка по нужную сторону EMA(trend_ema_period)
  donchian_trend_filter?: boolean;
  // ТФ проверки выхода; D — на закрытии дня
  exit_timeframe?: '60' | '240' | 'D' | null;
  // вход только если монета в нужной части рейтинга доходности за lookback_days среди universe
  rank_filter?: {
    universe: string[];
    lookback_days: number;
    min_history_days: number;
    max_percentile: number;
  } | null;
}

/** StrategyConfig */
export interface BotConfig {
  bot_type?: BotType;
  order_count: number;
  entry_size_usdt: number;
  step_percent: number;
  leverage: number;
  pyramiding_multiplier: number;
  sl_after_order3: number;
  sl_breakeven_on_order2: boolean;
  sl_breakeven_plus: number;
  dca_multiplier: number;
  dca_multiplier_price: number;
  sl_initial: number | null;
  use_trailing: boolean;
  trailing_percent: number;
  /** с какого ордера трейлинг; null — авто: со 2-го при безубытке, иначе с 3-го */
  trailing_from_order?: number | null;
  tp_percent: number;
  cycle: boolean;
  entry_signal?: EntrySignal | null;
  // bot_type=basket: монеты и правила рейтинга (schemas/bot.py BasketConfig)
  basket?: BasketConfig | null;
  phase2_after_steps?: number;
  add_stop_steps?: number;
  time_stop_minutes?: number | null;
  max_rearms?: number;
}

/** OpenPositionData */
export interface OpenPosition {
  id: number | null;
  average_price: number | null;
  current_sl: number | null;
  total_size: number;
  order_count: number;
  unrealized_pnl: number;
  last_order_price: number | null;
  opened_at: string;
}

export interface BasketConfig {
  symbols: string[];
  lookback_days: number;
  rebalance_days: number;
  top_pct: number;
  min_per_side: number;
  min_history_days: number;
  min_eligible: number;
}

export interface BasketLeg {
  symbol: string;
  side: Side;
  size_usdt: number;
  entry_price: number;
  price: number | null;
  unrealized_pnl: number | null;
}

/** runtime_state корзины (services/basket_runner.py); legs и unrealized_pnl — из живого снимка */
export interface BasketState {
  k?: number;
  longs?: string[];
  shorts?: string[];
  leg_usdt?: number;
  scores?: Record<string, number>;
  failed_opens?: string[];
  last_error?: string | null;
  last_rebalance_ms?: number;
  next_rebalance_ms?: number | null;
  rebalances?: number;
  realized?: number;
  legs?: BasketLeg[];
  unrealized_pnl?: number;
  marked_at_ms?: number;
}

/** StraddleState (domain/trading/straddle.py) + поле price из живого снимка */
export interface StraddleState {
  anchor: number;
  started_at: number;               // epoch, сек
  legs: Record<Side, [number, number][]>;  // [цена, USDT] ордеров стороны
  working: Side | null;
  adds: number;
  phase: number;
  stop: number;
  extreme: number;
  rearms: number;
  reset_needed: boolean;
  cycle_realized: number;
  realized: number;
  done: boolean;
  exit_reason: string;
  price?: number;
}

/** BotResponse */
export interface Bot {
  id: number;
  name: string;
  symbol: string;
  side: BotSide;
  config: BotConfig;
  state: BotStateName;
  is_active: boolean;
  total_pnl: number;
  exchange: Exchange;
  account_id: number | null;
  bybit_account_id: number | null;
  exchange_account_id?: number | null;
  limit_entry_price: number | null;
  straddle: StraddleState | null;
  basket?: BasketState | null;
  created_at: string;
  started_at: string | null;
  open_position: OpenPosition | null;
}

/** Тело POST /api/bots/ и PATCH /api/bots/{id} */
export interface BotPayload {
  name: string;
  symbol: string;
  side: BotSide;
  config: BotConfig;
  exchange: Exchange;
  account_id: number | null;
  bybit_account_id: number | null;
  exchange_account_id?: number | null;
}

export interface CryptorgAccount {
  id: number;
  name: string;
  webhook_url_hint: string;
  has_api_key: boolean;
  has_api_secret: boolean;
}

export interface BybitAccount {
  id: number;
  name: string;
  api_key_hint: string;
  testnet: boolean;
}

/** События WebSocket по ботам (services/websocket.py → broadcast_event) */
/** add_pyramiding_order.py → "pyramiding_order_added" */
export interface PyramidingOrderEvent {
  bot_id: number;
  symbol: string;
  side: Side;
  order_number: number;
  price: number;
  new_average_price: number;
  new_sl: number;
  total_size: number;
  last_order_price?: number;
  unrealized_pnl?: number;
}

export interface TrailingStopEvent {
  bot_id: number;
  new_sl: number;
  unrealized_pnl: number;
}

export interface BotEvent {
  bot_id: number;
}

export interface PriceUpdateEvent {
  symbol: string;
  price: number;
}

/** Ошибка axios с detail от FastAPI (строка или список ошибок валидации) */
export function apiErrorText(error: unknown, fallback = 'Ошибка запроса'): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (Array.isArray(detail)) return detail.map((e: { msg?: string }) => e.msg ?? '').join(', ');
  return typeof detail === 'string' ? detail : fallback;
}


// ---------- График ботов (/api/analytics/chart). Время — секунды UTC.
export interface ChartCandle { time: number; open: number; high: number; low: number; close: number; volume: number }
export interface ChartLine { id: string; name: string; style: 'line' | 'step'; points: { time: number; value: number }[] }
export interface ChartSignal { time: number; price: number; kind: 'entry' | 'exit'; reason: string }
export interface ChartBot {
  id: number; name: string; exchange: string; side: string;
  signal: Record<string, unknown> | null;
  overlay: { lines: ChartLine[]; signals: ChartSignal[] } | null;
  overlay_note: string | null;
}
export interface ChartOrder {
  bot_id: number; position_id: number; time: number; price: number; size: number;
  side: string; order_number: number; status: string;
}
export interface ChartExit {
  bot_id: number; position_id: number; time: number; price: number; reason: string;
  pnl: number; pnl_percent: number; fees: number | null; average_price: number;
  total_orders: number; opened_at: number | null;
}
export interface ChartOpenPosition {
  bot_id: number; position_id: number; average_price: number | null; current_sl: number | null;
  total_size: number | null; opened_at: number | null;
  /** тейк позиции (null — тейка нет или появится позже) */
  take_profit?: number | null;
  /** с какой цены трейлинг начнёт двигать стоп (null — трейлинга нет или уже двигает) */
  trailing_from?: number | null;
  /** где сработают оставшиеся ордера (добор пирамидинга / страховочный DCA) */
  planned_orders?: { number: number; price: number; size_usdt: number }[];
}
export interface BotsChart {
  symbol: string; timeframe: string; from: number; to: number;
  candles: ChartCandle[]; bots: ChartBot[];
  orders: ChartOrder[]; exits: ChartExit[]; open_positions: ChartOpenPosition[];
}
