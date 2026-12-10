import { redirect } from 'next/navigation';

// Старый адрес: закрытые сделки ботов — вкладка Bots → История
export default function Redirect({ searchParams }: { searchParams: Record<string, string> }) {
  const q = new URLSearchParams(searchParams).toString();
  redirect(`/bots?view=history${q ? '&' + q : ''}`);
}
