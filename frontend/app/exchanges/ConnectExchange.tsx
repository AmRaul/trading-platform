'use client';

import { useState } from 'react';
import type { TerminalAccount } from '@/lib/terminal';
import { apiError, terminalApi } from '@/lib/terminal';

/** Подключение счёта Bitget: ключ проверяется на бирже до сохранения, хранится зашифрованным. */
export default function ConnectExchange({ accounts, onClose, onChanged }: {
  accounts: TerminalAccount[]; onClose: () => void; onChanged: (key?: string) => void;
}) {
  const [form, setForm] = useState({ name: 'Bitget', api_key: '', api_secret: '', passphrase: '' });
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ text: string; ok: boolean } | null>(null);
  const bitget = accounts.filter(a => a.exchange === 'bitget');
  const ready = form.name.trim() && form.api_key.trim() && form.api_secret.trim() && form.passphrase.trim();

  const add = async () => {
    setBusy(true); setMsg(null);
    try {
      const r = (await terminalApi.addAccount({ exchange: 'bitget', ...form })).data;
      setMsg({ text: `Подключено: ${r.name}${r.equity != null ? ` · капитал ${r.equity.toFixed(2)} USDT` : ''}`, ok: true });
      setForm({ name: 'Bitget', api_key: '', api_secret: '', passphrase: '' });
      onChanged(`bitget:${r.id}`);
    } catch (e) {
      setMsg({ text: apiError(e), ok: false });
    } finally { setBusy(false); }
  };

  const remove = async (a: TerminalAccount) => {
    if (!window.confirm(`Удалить счёт Bitget «${a.name}» из kandle? Ключ на самой бирже удалите в настройках API Bitget.`)) return;
    try { await terminalApi.deleteAccount(a); onChanged(); } catch (e) { setMsg({ text: apiError(e), ok: false }); }
  };

  const inp = 'w-full bg-[#10181c] border border-[#1d292f] rounded px-2 py-1.5 text-xs font-mono';
  return (
    <div className="fixed inset-0 z-50 bg-black/60 flex items-center justify-center" onClick={onClose}>
      <div className="bg-[#0b1013] border border-[#1d292f] rounded-lg p-4 w-[420px] space-y-3 text-sm" onClick={e => e.stopPropagation()}>
        <div className="font-semibold">Подключить Bitget</div>
        <ol className="text-[11px] text-gray-400 list-decimal pl-4 space-y-0.5">
          <li>Bitget → профиль → API Management → Create API → «System-generated».</li>
          <li>Придумайте passphrase (пароль ключа) — он нужен здесь.</li>
          <li>Права: Futures — «Read» и «Trade» (Orders, Holdings). <b className="text-amber-400">Вывод (Withdraw) не включать</b> — ключ с выводом сервер не примет.</li>
          <li><b className="text-amber-400">Привязка к IP обязательна</b>: укажите IP сервера kandle (он будет в ошибке, если не указать).</li>
        </ol>
        {(['name', 'api_key', 'api_secret', 'passphrase'] as const).map(k => (
          <label key={k} className="block space-y-1">
            <span className="text-[11px] text-gray-400">{{ name: 'Название', api_key: 'API Key', api_secret: 'Secret Key', passphrase: 'Passphrase' }[k]}</span>
            <input className={inp} value={form[k]} autoComplete="off"
              type={k === 'api_secret' || k === 'passphrase' ? 'password' : 'text'}
              onChange={e => setForm({ ...form, [k]: e.target.value })} />
          </label>
        ))}
        {msg && <div className={`text-xs rounded p-2 ${msg.ok ? 'bg-[#0c2523] text-[#5fe3bd]' : 'bg-[#28161a] text-[#f47b69]'}`}>{msg.text}</div>}
        <div className="flex gap-2 justify-end">
          <button onClick={onClose} className="px-3 py-1.5 rounded text-xs text-gray-400 hover:text-white">Закрыть</button>
          <button disabled={!ready || busy} onClick={add}
            className="px-3 py-1.5 rounded text-xs bg-[#0c2523] text-[#5fe3bd] disabled:opacity-40">{busy ? 'Проверяю ключ…' : 'Проверить и подключить'}</button>
        </div>
        {bitget.length > 0 && (
          <div className="border-t border-[#1d292f] pt-2 space-y-1">
            <div className="text-[11px] text-gray-400">Подключённые счета Bitget</div>
            {bitget.map(a => (
              <div key={a.id} className="flex items-center text-xs">
                <span>{a.name}</span>
                <button onClick={() => remove(a)} className="ml-auto text-[#f47b69] hover:underline">удалить</button>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
