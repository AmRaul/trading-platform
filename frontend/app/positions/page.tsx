import { redirect } from 'next/navigation';

// Старый адрес: открытые позиции ботов — вкладка Bots → Позиции
export default function Redirect({ searchParams }: { searchParams: Record<string, string> }) {
  const q = new URLSearchParams(searchParams).toString();
  redirect(`/bots?view=positions${q ? '&' + q : ''}`);
}
