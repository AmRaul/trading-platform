import type { EntrySignal } from '@/lib/types';

// Параметры MRC по умолчанию совпадают с бэктестом стратегии MRC DCA (length 200, outer 2.415, hlc3)
const DEFAULT_ENTRY_SIGNAL: EntrySignal = {
  type: 'mrc',
  timeframe: '15',
  entry_band: 2,
  trend_ema_period: 200,
  trend_timeframe: 'D',
};

const TF_LABEL: Record<string, string> = { '60': '1h', '240': '4h', D: 'дневке' };

function donchianExit(s: EntrySignal) {
  return s.donchian_exit_mode === 'ema' ? `EMA${s.exit_ema_period ?? 20}` : `${s.donchian_exit_days ?? 10}`;
}

function donchianLabel(s: EntrySignal) {
  const exit = s.donchian_exit_mode === 'ema'
    ? `ниже EMA${s.exit_ema_period ?? 20} дневок`
    : `по минимуму ${s.donchian_exit_days ?? 10} дней`;
  const stop = s.atr_stop_mult
    ? `, стоп ${s.atr_stop_mult} ATR${s.atr_period ?? 14} от входа, риск $${s.risk_per_trade_usdt ?? '—'}`
    : '';
  const tf = TF_LABEL[s.timeframe] ?? `${s.timeframe}m`;
  const channel = s.donchian_channel === 'signal'
    ? `${s.donchian_entry_days ?? 20} свечей ${tf}`
    : `${s.donchian_entry_days ?? 20} дней`;
  const filter = s.donchian_trend_filter && s.trend_ema_period
    ? `, только при дневке выше EMA${s.trend_ema_period}`
    : '';
  const exitTf = s.exit_timeframe === 'D' ? 'на закрытии дня' : `(${tf})`;
  return `Вход по пробою максимума ${channel}${filter}, выход ${exit} ${exitTf}${stop}`;
}

export function signalName(s: EntrySignal | null | undefined) {
  if (s?.type === 'donchian') {
    const stop = s.atr_stop_mult ? ` · стоп ${s.atr_stop_mult} ATR` : '';
    const ch = s.donchian_channel === 'signal' ? `${TF_LABEL[s.timeframe] ?? s.timeframe} ` : '';
    return `Donchian ${ch}${s.donchian_entry_days ?? 20}/${donchianExit(s)}${stop}`;
  }
  return s?.type === 'supertrend' ? `Supertrend ${s.timeframe}m` : 'MRC';
}

export function trendLabel(s: EntrySignal | null | undefined) {
  if (!s?.trend_ema_period) return '';
  const fast = s.trend_ema_fast ? `EMA${s.trend_ema_fast}/` : 'EMA';
  return ` · ${fast}${s.trend_ema_period} ${TF_LABEL[s.trend_timeframe] ?? s.trend_timeframe}`;
}

export default function EntrySignalFields({
  value,
  onChange,
}: {
  value: EntrySignal | null;
  onChange: (v: EntrySignal | null) => void;
}) {
  return (
    <div className="col-span-2 border-t border-gray-700 pt-2">
      <label className="flex items-center gap-1.5 cursor-pointer text-xs">
        <input
          type="checkbox"
          checked={!!value}
          onChange={(e) => onChange(e.target.checked ? { ...DEFAULT_ENTRY_SIGNAL } : null)}
        />
        {value?.type === 'donchian'
          ? donchianLabel(value)
          : value?.type === 'supertrend'
          ? `Вход по развороту ${signalName(value)}${trendLabel(value)}`
          : 'Вход по сигналу MRC (15m, полоса 2)'}
      </label>
      {value && value.type !== 'donchian' && (
        <div className="flex items-center gap-2 mt-2 text-xs">
          <span className="text-gray-400">
            Фильтр тренда EMA на {TF_LABEL[value.trend_timeframe] ?? value.trend_timeframe}
          </span>
          <input
            type="number"
            min={2}
            max={500}
            placeholder="выкл"
            value={value.trend_ema_period ?? ''}
            onChange={(e) =>
              onChange({ ...value, trend_ema_period: e.target.value ? parseInt(e.target.value) : null })
            }
            className="w-20 px-2 py-1 bg-gray-700 border border-gray-600 rounded"
          />
        </div>
      )}
    </div>
  );
}
