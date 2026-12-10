'use client';

import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Key, Plus } from 'lucide-react';
import { apiError, terminalApi } from '@/lib/terminal';
import ConnectExchange from '@/app/terminal/ConnectExchange';

export default function BitgetSection() {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { data = [], isLoading } = useQuery({
    queryKey: ['terminal-accounts'],
    queryFn: async () => (await terminalApi.accounts()).data,
  });
  const accounts = data.filter(a => a.exchange === 'bitget');
  const refresh = () => qc.invalidateQueries({ queryKey: ['terminal-accounts'] });

  const remove = async (id: number, name: string) => {
    if (!window.confirm(`Удалить счёт Bitget «${name}» из kandle? Ключ на самой бирже удалите в настройках API Bitget.`)) return;
    setError(null);
    try { await terminalApi.deleteAccount({ exchange: 'bitget', id }); refresh(); } catch (e) { setError(apiError(e)); }
  };

  return (
    <div>
      <div className="flex items-center justify-between mb-6">
        <h2 className="text-xl font-semibold">Bitget</h2>
        <button onClick={() => setOpen(true)}
          className="flex items-center gap-2 px-4 py-2 bg-blue-600 hover:bg-blue-700 rounded-lg font-medium transition-colors">
          <Plus size={16} /> Add Account
        </button>
      </div>
      <p className="text-gray-500 text-sm mb-6">
        USDT-M фьючерсы Bitget через API: терминал и боты. Нужны API Key, Secret Key и Passphrase с правами
        Futures Read + Trade, без вывода. Ключи хранятся в зашифрованном виде.
      </p>
      {error && <p className="text-sm text-red-400 mb-4">{error}</p>}
      {isLoading && <p className="text-gray-400">Loading...</p>}
      {!isLoading && accounts.length === 0 && (
        <div className="text-center py-16 text-gray-500">
          <Key size={48} className="mx-auto mb-4 opacity-30" />
          <p>No Bitget accounts yet — add your API key, secret and passphrase</p>
        </div>
      )}
      <div className="grid gap-4">
        {accounts.map(a => (
          <div key={a.id} className="bg-gray-800 rounded-lg border border-gray-700 p-5 flex items-center justify-between">
            <div>
              <p className="text-lg font-semibold">{a.name}</p>
              <p className="text-sm text-gray-400">USDT-M фьючерсы · режим хеджа</p>
            </div>
            <button onClick={() => remove(a.id, a.name)} className="text-sm text-red-400 hover:underline">Удалить</button>
          </div>
        ))}
      </div>
      {open && <ConnectExchange accounts={data} onClose={() => setOpen(false)} onChanged={refresh} />}
    </div>
  );
}
