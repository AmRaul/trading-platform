import { redirect } from 'next/navigation';

// Старый адрес: график ботов — вкладка Bots → График
export default function Redirect({ searchParams }: { searchParams: Record<string, string> }) {
  const q = new URLSearchParams(searchParams).toString();
  redirect(`/bots?view=chart${q ? '&' + q : ''}`);
}
