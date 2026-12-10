'use client';

import { Suspense } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import Navbar from '@/components/Navbar';
import BybitSection from './BybitSection';
import BitgetSection from './BitgetSection';
import CryptorgSection from './CryptorgSection';

// Новая биржа — строка здесь и свой раздел
const TABS = [
  { key: 'bybit', label: 'Bybit', Section: BybitSection },
  { key: 'bitget', label: 'Bitget', Section: BitgetSection },
  { key: 'cryptorg', label: 'Cryptorg', Section: CryptorgSection },
] as const;

function Exchanges() {
  const router = useRouter();
  const params = useSearchParams();
  const tab = TABS.find(t => t.key === params.get('tab')) ?? TABS[0];
  return (
    <div className="max-w-4xl mx-auto px-4 py-8">
      <h1 className="text-3xl font-bold mb-2">Exchange Accounts</h1>
      <p className="text-gray-500 text-sm mb-6">Ключи бирж для ботов, терминала и портфеля. Права — торговля и чтение, без вывода.</p>
      <div className="flex gap-1 border-b border-gray-700 mb-6">
        {TABS.map(t => (
          <button key={t.key} onClick={() => router.replace(`/exchanges?tab=${t.key}`)}
            className={`px-4 py-2 text-sm font-medium -mb-px border-b-2 transition-colors ${
              t.key === tab.key ? 'border-blue-500 text-white' : 'border-transparent text-gray-400 hover:text-white'}`}>
            {t.label}
          </button>
        ))}
      </div>
      <tab.Section />
    </div>
  );
}

export default function ExchangesPage() {
  return (
    <div className="min-h-screen bg-gray-900 text-white">
      <Navbar />
      <Suspense fallback={null}><Exchanges /></Suspense>
    </div>
  );
}
