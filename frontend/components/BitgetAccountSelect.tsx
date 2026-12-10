'use client';

import Link from 'next/link';
import { useQuery } from '@tanstack/react-query';
import { terminalApi } from '@/lib/terminal';

/** Выбор счёта Bitget для бота. Счета подключаются в терминале (кнопка «+ Bitget»). */
export default function BitgetAccountSelect({ value, onChange, className }: {
  value: number | null; onChange: (id: number | null) => void; className?: string;
}) {
  const { data = [] } = useQuery({
    queryKey: ['terminal-accounts'],
    queryFn: async () => (await terminalApi.accounts()).data,
  });
  const bitget = data.filter(a => a.exchange === 'bitget');
  return (
    <div className="col-span-2">
      <label className="block text-xs text-gray-400 mb-1">Аккаунт Bitget</label>
      <select value={value ?? ''} onChange={e => onChange(e.target.value ? Number(e.target.value) : null)} required
        className={className ?? 'w-full px-2 py-1.5 text-sm bg-gray-700 border border-gray-600 rounded'}>
        <option value="">— Выберите аккаунт —</option>
        {bitget.map(a => <option key={a.id} value={a.id}>{a.name}</option>)}
      </select>
      <p className="text-[11px] text-gray-500 mt-1">
        {bitget.length === 0 ? <>Нет счетов Bitget — <Link href="/exchanges?tab=bitget" className="underline">добавьте в Exchange Accounts</Link>. </> : null}
        Бот работает в режиме хеджа (терминал включает его сам). Цены и сигналы — с Bybit, ордера — на Bitget.
      </p>
    </div>
  );
}
