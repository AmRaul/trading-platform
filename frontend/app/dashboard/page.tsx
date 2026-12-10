import { redirect } from 'next/navigation';

// Старый адрес: сводка переехала в Portfolio и Bots
export default function Redirect({ searchParams }: { searchParams: Record<string, string> }) {
  const q = new URLSearchParams(searchParams).toString();
  redirect(`/portfolio${q ? '?' + q : ''}`);
}
