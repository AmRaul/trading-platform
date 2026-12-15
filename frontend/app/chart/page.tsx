import { redirect } from 'next/navigation';

// Старый адрес: график ботов — вкладка Bots → График
export default async function Redirect({ searchParams }: { searchParams: Promise<Record<string, string>> }) {
  const q = new URLSearchParams(await searchParams).toString();
  redirect(`/bots?view=chart${q ? '&' + q : ''}`);
}
