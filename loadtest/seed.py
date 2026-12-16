"""Пользователи для нагрузочного теста: load1..loadN (одобрены), у каждого — счёт Bybit с фальшивым ключом
(зашифрован ключом шлюза, иначе не построить подсказку «...ключ»). Запуск в контейнере шлюза:
python /loadtest/seed.py 500"""
import asyncio
import sys

sys.path.insert(0, "/app")

from sqlalchemy import select  # noqa: E402

from app.core.database import AsyncSessionLocal  # noqa: E402
from app.core.encryption import encrypt  # noqa: E402
from app.core.security import get_password_hash  # noqa: E402
from app.models import User  # noqa: E402
from app.models.bybit_account import BybitAccount  # noqa: E402

PASSWORD = "LoadTest#2026"


async def main(n: int) -> None:
    hashed = get_password_hash(PASSWORD)   # bcrypt медленный — один хеш на всех
    async with AsyncSessionLocal() as db:
        have = set((await db.execute(select(User.username).where(User.username.like("load%")))).scalars().all())
        users = [User(username=f"load{i}", hashed_password=hashed, approved=True, is_active=True)
                 for i in range(1, n + 1) if f"load{i}" not in have]
        db.add_all(users)
        await db.flush()
        db.add_all([BybitAccount(user_id=u.id, name="fake", api_key=encrypt(f"fake-key-{u.id:08d}"),
                                 api_secret=encrypt("fake-secret"), testnet=False) for u in users])
        for acc in (await db.execute(select(BybitAccount).where(BybitAccount.api_key == "fake-key"))).scalars():
            acc.api_key, acc.api_secret = encrypt(f"fake-key-{acc.id:08d}"), encrypt("fake-secret")
        await db.commit()
    print(f"seeded {len(users)} users (всего load*: {len(have) + len(users)})")


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 500))
