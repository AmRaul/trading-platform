import { redirect } from 'next/navigation';

// Скринер переехал в терминал (панель «Скринер» слева от графика)
export default function ScreenerRedirect() {
  redirect('/terminal');
}
