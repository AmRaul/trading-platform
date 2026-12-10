'use client';

import { useQuery } from '@tanstack/react-query';
import { RefreshCw } from 'lucide-react';
import { portfolioApi } from '@/lib/api';

interface Pos {
  symbol: string; side: 'LONG' | 'SHORT'; size: number; avg_price: number; mark_price: number | null;
  value_usdt: number; unrealized_pnl: number | null; stop_loss: number | null; leverage: string | null;
  forward_test?: string | null; bot: { bot_id: number; name: string } | null;
}
interface Balance { equity: number | null; wallet: number | null; available: number | null; unrealized_pnl: number | null; margin: number | null; account_type: string }
interface Account {
  kind: 'bybit' | 'cryptorg'; id: number; name: string; ok: boolean; error: string | null;
  balance?: Balance | null; balance_error?: string | null; positions: Pos[];
}
interface Data {
  accounts: Account[];
  paper: { positions: Pos[]; unrealized_pnl: number; value_usdt: number };
  summary: { equity_usdt: number; accounts_without_balance: string[]; open_positions: number; unrealized_pnl: number };
}

const money = (v: number | null | undefined) =>
  v === null || v === undefined ? '—' : v.toLocaleString('ru-RU', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const price = (v: number | null | undefined) =>
  v === null || v === undefined ? '—' : v.toLocaleString('ru-RU', { maximumFractionDigits: v >= 100 ? 2 : 6 });
const pnlClass = (v: number | null | undefined) =>
  v === null || v === undefined ? 'text-gray-400' : v > 0 ? 'text-green-400' : v < 0 ? 'text-red-400' : 'text-gray-300';
const KIND: Record<string, string> = { bybit: 'Bybit', bitget: 'Bitget', cryptorg: 'Cryptorg', paper: 'Бумага' };

function Stat({ label, value, cls = '' }: { label: string; value: string; cls?: string }) {
  return (
    <div>
      <div className="text-xs text-gray-400">{label}</div>
      <div className={`text-lg font-semibold tabular-nums whitespace-nowrap ${cls}`}>{value}</div>
    </div>
  );
}

function PositionsTable({ rows, paper = false }: { rows: Pos[]; paper?: boolean }) {
  if (rows.length === 0) return <p className="text-gray-500 text-sm">Открытых позиций нет.</p>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="text-gray-400 border-b border-gray-700">
            <th className="text-left py-2 font-medium">Монета</th>
            <th className="text-right py-2 font-medium">Размер</th>
            <th className="text-right py-2 font-medium">Вход</th>
            <th className="text-right py-2 font-medium">Mark</th>
            <th className="text-right py-2 font-medium">Объём, USDT</th>
            <th className="text-right py-2 font-medium">PnL</th>
            <th className="text-right py-2 font-medium">Стоп</th>
            <th className="text-left py-2 pl-4 font-medium">Бот</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(p => (
            <tr key={`${p.symbol}-${p.side}`} className="border-b border-gray-700/50">
              <td className="py-2 whitespace-nowrap">
                {p.symbol.replace(/USDT$/, '')}{' '}
                <span className={`text-xs ${p.side === 'LONG' ? 'text-green-400' : 'text-red-400'}`}>{p.side}</span>
                {p.leverage && <span className="text-xs text-gray-500"> {p.leverage}x</span>}
              </td>
              <td className="py-2 text-right tabular-nums">{price(p.size)}</td>
              <td className="py-2 text-right tabular-nums">{price(p.avg_price)}</td>
              <td className="py-2 text-right tabular-nums">{price(p.mark_price)}</td>
              <td className="py-2 text-right tabular-nums">{money(p.value_usdt)}</td>
              <td className={`py-2 text-right tabular-nums ${pnlClass(p.unrealized_pnl)}`}>{money(p.unrealized_pnl)}</td>
              <td className="py-2 text-right tabular-nums">{price(p.stop_loss)}</td>
              <td className="py-2 pl-4">
                {p.bot ? (
                  <a href={`/bots?view=chart&bot=${p.bot.bot_id}`} className="text-blue-400 hover:underline">{p.bot.name}</a>
                ) : (
                  <span className="text-yellow-400">{paper ? '—' : 'не наш бот'}</span>
                )}
                {p.forward_test && <span className="block text-xs text-gray-500">{p.forward_test}</span>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function AccountCard({ a }: { a: Account }) {
  const b = a.balance;
  return (
    <div className="bg-gray-800 rounded-lg p-5">
      <div className="flex items-baseline gap-2 mb-3">
        <span className="text-lg font-semibold">{a.name}</span>
        <span className="text-xs px-2 py-0.5 rounded bg-gray-700 text-gray-300">{KIND[a.kind]}</span>
      </div>
      {!a.ok ? (
        <p className="text-yellow-400 text-sm">{a.error}</p>
      ) : (
        <>
          {b ? (
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-4 mb-4">
              <Stat label="Капитал" value={money(b.equity)} />
              <Stat label="Свободно" value={money(b.available)} />
              <Stat label="Маржа в позициях" value={money(b.margin)} />
              <Stat label="Нереализованный PnL" value={money(b.unrealized_pnl)} cls={pnlClass(b.unrealized_pnl)} />
            </div>
          ) : (
            <p className="text-yellow-400 text-sm mb-3">Баланс не получен: {a.balance_error}</p>
          )}
          <PositionsTable rows={a.positions} />
        </>
      )}
    </div>
  );
}

export default function ExchangesSection() {
  const { data, isLoading, isFetching, error, refetch } = useQuery<Data>({
    queryKey: ['portfolio-exchanges'],
    queryFn: async () => (await portfolioApi.exchanges()).data,
    refetchInterval: 60_000,
  });

  return (
    <section className="mb-10">
      <div className="flex items-center justify-between mb-3">
        <h2 className="text-xl font-semibold">Биржи</h2>
        <button onClick={() => refetch()} disabled={isFetching} className="flex items-center gap-1 text-sm text-gray-400 hover:text-white disabled:opacity-50">
          <RefreshCw size={14} className={isFetching ? 'animate-spin' : ''} /> обновить
        </button>
      </div>

      {isLoading && <p className="text-gray-400">Читаю балансы и позиции бирж…</p>}
      {error && <p className="text-red-400">Не удалось загрузить данные бирж.</p>}

      {data && (
        <>
          <div className="bg-gray-800 rounded-lg p-5 mb-4 grid grid-cols-2 sm:grid-cols-3 gap-4">
            <Stat label="Капитал на биржах, USDT" value={money(data.summary.equity_usdt)} />
            <Stat label="Открытых позиций" value={String(data.summary.open_positions)} />
            <Stat label="Нереализованный PnL" value={money(data.summary.unrealized_pnl)} cls={pnlClass(data.summary.unrealized_pnl)} />
            {data.summary.accounts_without_balance.length > 0 && (
              <p className="col-span-full text-yellow-400 text-sm">
                Без баланса в итоге: {data.summary.accounts_without_balance.join(', ')}
              </p>
            )}
          </div>

          {data.accounts.length === 0 && (
            <p className="text-gray-500 text-sm mb-4">Биржевых аккаунтов нет — добавьте в Setup → Exchange Accounts.</p>
          )}
          <div className="grid gap-4">
            {data.accounts.map(a => <AccountCard key={`${a.kind}-${a.id}`} a={a} />)}

            {data.paper.positions.length > 0 && (
              <div className="bg-gray-800 rounded-lg p-5">
                <div className="flex items-baseline gap-2 mb-3">
                  <span className="text-lg font-semibold">Бумажные боты</span>
                  <span className="text-xs px-2 py-0.5 rounded bg-gray-700 text-gray-300">{KIND.paper}</span>
                </div>
                <div className="grid grid-cols-2 gap-4 mb-4">
                  <Stat label="Объём позиций, USDT" value={money(data.paper.value_usdt)} />
                  <Stat label="Нереализованный PnL" value={money(data.paper.unrealized_pnl)} cls={pnlClass(data.paper.unrealized_pnl)} />
                </div>
                <PositionsTable rows={data.paper.positions} paper />
                <p className="text-xs text-gray-500 mt-2">PnL по mark-цене Bybit, без комиссии выхода. В итог капитала бумага не входит.</p>
              </div>
            )}
          </div>
        </>
      )}
    </section>
  );
}
