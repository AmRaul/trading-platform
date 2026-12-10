import { redirect } from 'next/navigation';

// Старый адрес: ключи всех бирж теперь на /exchanges
export default function BybitAccountsRedirect() {
  redirect('/exchanges?tab=bybit');
}
