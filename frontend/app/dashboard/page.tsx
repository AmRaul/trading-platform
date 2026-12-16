import { redirect } from 'next/navigation';

// Старый адрес: сводка переехала в Portfolio и Bots
export default async function Redirect({ searchParams }: { searchParams: Promise<Record<string, string>> }) {
  const q = new URLSearchParams(await searchParams).toString();
  redirect(`/portfolio${q ? '?' + q : ''}`);
}
