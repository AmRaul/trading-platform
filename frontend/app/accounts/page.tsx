import { redirect } from 'next/navigation';

// Старый адрес: ключи всех бирж теперь на /exchanges (страница счёта /accounts/[id] осталась)
export default function AccountsRedirect() {
  redirect('/exchanges?tab=cryptorg');
}
