'use client';

import { useState } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { walletsApi } from '@/lib/api';
import Navbar from '@/components/Navbar';
import ExchangesSection from './ExchangesSection';
import { Plus, Trash2, RefreshCw, Wallet as WalletIcon, Copy, Check } from 'lucide-react';

interface Asset { symbol: string; amount: number; native: boolean; usdt: number | null }
interface ChainBalance { chain: string; name: string; assets: Asset[]; usdt: number; error: string | null }
interface WalletBalance {
  id: number; name: string; address: string;
  chains: ChainBalance[]; total_usdt: number | null; errors: string[];
}
interface Balances { wallets: WalletBalance[]; total_usdt: number | null }

const ADDRESS_RE = /^0x[0-9a-fA-F]{40}$/;

const usd = (v: number | null | undefined) =>
  v === null || v === undefined ? '—' : v.toLocaleString('ru-RU', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

const amount = (v: number) =>
  v.toLocaleString('ru-RU', { maximumFractionDigits: v >= 1 ? 4 : 6 });

const short = (a: string) => `${a.slice(0, 6)}…${a.slice(-4)}`;

function errorText(e: unknown): string {
  const d = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof d === 'string' ? d : 'Не удалось сохранить';
}

function CopyAddress({ address }: { address: string }) {
  const [done, setDone] = useState(false);
  return (
    <button
      onClick={async () => {
        try { await navigator.clipboard.writeText(address); setDone(true); setTimeout(() => setDone(false), 1500); } catch { /* нет доступа */ }
      }}
      className="inline-flex items-center gap-1 font-mono text-xs text-gray-400 hover:text-gray-200"
      title={address}
    >
      {short(address)} {done ? <Check size={12} /> : <Copy size={12} />}
    </button>
  );
}

function WalletCard({ w, onDelete }: { w: WalletBalance; onDelete: () => void }) {
  const chains = w.chains.filter(c => c.assets.length > 0 || c.error);
  return (
    <div className="bg-gray-800 rounded-lg p-5">
      <div className="flex items-start justify-between gap-4 mb-4">
        <div>
          <div className="text-lg font-semibold">{w.name}</div>
          <CopyAddress address={w.address} />
        </div>
        <div className="text-right">
          <div className="text-2xl font-semibold tabular-nums">{usd(w.total_usdt)} <span className="text-sm text-gray-400">USDT</span></div>
          <button onClick={onDelete} className="mt-1 inline-flex items-center gap-1 text-xs text-gray-500 hover:text-red-400">
            <Trash2 size={12} /> убрать
          </button>
        </div>
      </div>

      {w.errors.length > 0 && (
        <p className="text-yellow-400 text-sm mb-3">Не ответили: {w.errors.join(', ')}. Итог без них не считается — обновите позже.</p>
      )}

      {chains.length === 0 ? (
        <p className="text-gray-500 text-sm">В отслеживаемых сетях пусто.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-gray-400 border-b border-gray-700">
                <th className="text-left py-2 font-medium">Сеть</th>
                <th className="text-left py-2 font-medium">Монета</th>
                <th className="text-right py-2 font-medium">Количество</th>
                <th className="text-right py-2 font-medium">USDT</th>
              </tr>
            </thead>
            <tbody>
              {chains.map(c =>
                c.error ? (
                  <tr key={c.chain} className="border-b border-gray-700/50">
                    <td className="py-2">{c.name}</td>
                    <td colSpan={3} className="py-2 text-yellow-400">{c.error}</td>
                  </tr>
                ) : (
                  c.assets.map((a, i) => (
                    <tr key={`${c.chain}-${a.symbol}`} className="border-b border-gray-700/50">
                      <td className="py-2 text-gray-300">{i === 0 ? c.name : ''}</td>
                      <td className="py-2">{a.symbol}</td>
                      <td className="py-2 text-right tabular-nums">{amount(a.amount)}</td>
                      <td className="py-2 text-right tabular-nums whitespace-nowrap">{usd(a.usdt)}</td>
                    </tr>
                  ))
                )
              )}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

export default function PortfolioPage() {
  const qc = useQueryClient();
  const [name, setName] = useState('');
  const [address, setAddress] = useState('');
  const [formError, setFormError] = useState('');

  const { data, isLoading, isFetching, error, refetch } = useQuery<Balances>({
    queryKey: ['wallet-balances'],
    queryFn: async () => (await walletsApi.balances()).data,
    refetchInterval: 120_000,
  });

  const create = useMutation({
    mutationFn: () => walletsApi.create({ name: name.trim(), address: address.trim() }),
    onSuccess: () => { setName(''); setAddress(''); setFormError(''); qc.invalidateQueries({ queryKey: ['wallet-balances'] }); },
    onError: (e) => setFormError(errorText(e)),
  });

  const remove = useMutation({
    mutationFn: (id: number) => walletsApi.delete(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['wallet-balances'] }),
  });

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!ADDRESS_RE.test(address.trim())) { setFormError('Адрес: 0x и 40 символов, как в MetaMask'); return; }
    create.mutate();
  };

  const wallets = data?.wallets ?? [];

  return (
    <div className="min-h-screen bg-gray-900 text-white">
      <Navbar />
      <div className="max-w-5xl mx-auto px-4 py-8">
        <h1 className="text-3xl font-bold mb-6">Portfolio</h1>
        <ExchangesSection />

        <div className="flex flex-wrap items-end justify-between gap-4 mb-2">
          <h2 className="text-xl font-semibold">Кошельки</h2>
          {wallets.length > 0 && (
            <div className="text-right">
              <div className="text-sm text-gray-400">Всего в кошельках</div>
              <div className="text-3xl font-semibold tabular-nums">{usd(data?.total_usdt)} <span className="text-base text-gray-400">USDT</span></div>
            </div>
          )}
        </div>
        <p className="text-gray-500 text-sm mb-6">
          Кошельки только на чтение: нужен публичный адрес, ключи и подписи не нужны. Сети: Ethereum, BNB Chain, Arbitrum, Base, Polygon;
          монеты: нативная, USDT и USDC. Цены нативных монет — спот Bybit, стейблкоины по 1.
        </p>

        <form onSubmit={submit} className="bg-gray-800 rounded-lg p-4 mb-6 flex flex-wrap gap-3 items-start">
          <input
            value={name} onChange={e => setName(e.target.value)} placeholder="Название, например MetaMask"
            className="flex-1 min-w-[12rem] bg-gray-700 rounded px-3 py-2 text-base outline-none focus:ring-2 focus:ring-blue-500"
          />
          <input
            value={address} onChange={e => { setAddress(e.target.value); setFormError(''); }} placeholder="0x…"
            className="flex-[2] min-w-[16rem] bg-gray-700 rounded px-3 py-2 text-base font-mono outline-none focus:ring-2 focus:ring-blue-500"
          />
          <button
            type="submit" disabled={create.isPending || !address.trim()}
            className="flex items-center gap-2 px-4 py-2 bg-blue-600 hover:bg-blue-700 disabled:opacity-50 rounded font-medium"
          >
            <Plus size={16} /> Добавить
          </button>
          {formError && <p className="w-full text-red-400 text-sm">{formError}</p>}
        </form>

        <div className="flex items-center justify-end mb-3">
          {wallets.length > 0 && (
            <button onClick={() => refetch()} disabled={isFetching} className="flex items-center gap-1 text-sm text-gray-400 hover:text-white disabled:opacity-50">
              <RefreshCw size={14} className={isFetching ? 'animate-spin' : ''} /> обновить
            </button>
          )}
        </div>

        {isLoading && <p className="text-gray-400">Читаю балансы по сетям…</p>}
        {error && <p className="text-red-400">Не удалось загрузить балансы.</p>}

        {!isLoading && !error && wallets.length === 0 && (
          <div className="text-center py-16 text-gray-500">
            <WalletIcon size={48} className="mx-auto mb-4 opacity-30" />
            <p>Добавьте адрес кошелька — балансы подтянутся сами</p>
          </div>
        )}

        <div className="grid gap-4">
          {wallets.map(w => (
            <WalletCard
              key={w.id} w={w}
              onDelete={() => { if (window.confirm(`Убрать кошелёк «${w.name}»?`)) remove.mutate(w.id); }}
            />
          ))}
        </div>
      </div>
    </div>
  );
}
