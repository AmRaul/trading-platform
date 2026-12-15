import { redirect } from 'next/navigation';

// Старый адрес: закрытые сделки ботов — вкладка Bots → История
export default async function Redirect({ searchParams }: { searchParams: Promise<Record<string, string>> }) {
  const q = new URLSearchParams(await searchParams).toString();
  redirect(`/bots?view=history${q ? '&' + q : ''}`);
}
