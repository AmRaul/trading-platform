import { redirect } from 'next/navigation';

// Старый адрес: открытые позиции ботов — вкладка Bots → Позиции
export default async function Redirect({ searchParams }: { searchParams: Promise<Record<string, string>> }) {
  const q = new URLSearchParams(await searchParams).toString();
  redirect(`/bots?view=positions${q ? '&' + q : ''}`);
}
