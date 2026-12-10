'use client';

import { Suspense } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { useQuery } from '@tanstack/react-query';
import Navbar from '@/components/Navbar';
import { botsApi } from '@/lib/api';
import type { Bot } from '@/lib/types';
import BotsList from './_components/BotsList';
import PositionsTab from './_components/PositionsTab';
import HistoryTab from './_components/HistoryTab';
import ChartTab from './_components/ChartTab';

// Всё про ботов на одной странице: список, их открытые позиции, закрытые сделки, график
const VIEWS = [
  { key: 'list', label: 'Боты', View: BotsList },
  { key: 'positions', label: 'Позиции', View: PositionsTab },
  { key: 'history', label: 'История', View: HistoryTab },
  { key: 'chart', label: 'График', View: ChartTab },
] as const;

function Bots() {
  const router = useRouter();
  const params = useSearchParams();
  const view = VIEWS.find(v => v.key === params.get('view')) ?? VIEWS[0];
  const { data: bots = [] } = useQuery<Bot[]>({
    queryKey: ['bots'],
    queryFn: async () => (await botsApi.getAll()).data,
  });
  const active = bots.filter(b => b.is_active).length;
  const inPosition = bots.filter(b => b.open_position).length;
  const pnl = bots.reduce((s, b) => s + (b.total_pnl || 0), 0);

  return (
    <div className={`mx-auto px-3 py-4 ${view.key === 'chart' ? 'max-w-[1600px]' : 'max-w-7xl'}`}>
      <div className="flex flex-wrap items-center gap-x-6 gap-y-2 mb-3">
        <h1 className="text-xl font-bold">Bots</h1>
        <div className="flex gap-4 text-sm text-gray-400">
          <span>активных <b className="text-white">{active}</b></span>
          <span>в позиции <b className="text-white">{inPosition}</b></span>
          <span>PnL всех ботов <b className={pnl >= 0 ? 'text-green-400' : 'text-red-400'}>{pnl >= 0 ? '+' : ''}{pnl.toFixed(2)} $</b></span>
        </div>
      </div>
      <div className="flex gap-1 border-b border-gray-700 mb-4">
        {VIEWS.map(v => (
          <button key={v.key} onClick={() => router.replace(v.key === 'list' ? '/bots' : `/bots?view=${v.key}`)}
            className={`px-4 py-2 text-sm font-medium -mb-px border-b-2 transition-colors ${
              v.key === view.key ? 'border-blue-500 text-white' : 'border-transparent text-gray-400 hover:text-white'}`}>
            {v.label}
          </button>
        ))}
      </div>
      <view.View />
    </div>
  );
}

export default function BotsPage() {
  return (
    <div className="min-h-screen bg-gray-900 text-white">
      <Navbar />
      <Suspense fallback={null}><Bots /></Suspense>
    </div>
  );
}
