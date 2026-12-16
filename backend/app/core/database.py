from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker
from sqlalchemy.orm import declarative_base
from app.core.config import settings

# Пул: 10 постоянных + 10 запасных на процесс (api, trader, шлюз — каждый свой; Postgres держит 100).
# pool_pre_ping — после рестарта Postgres мёртвые соединения не отдаются запросам.
engine = create_async_engine(settings.DATABASE_URL, echo=False, future=True,
                             pool_size=10, max_overflow=10, pool_timeout=15, pool_pre_ping=True)

# Create async session factory
AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False
)

# Base class for models
Base = declarative_base()


async def release(db: AsyncSession) -> None:
    """Вернуть соединение в пул до долгого ожидания (биржа, шлюз бирж).

    Сессия держит соединение до конца транзакции: роут, который прочитал счёт и ждёт биржу 0,3–10 с,
    занимал его всё это время — на нагрузочном тесте 15 таких запросов выбирали весь пул, и вставали
    даже запросы без биржи. Загруженные объекты остаются (expire_on_commit=False), следующий запрос
    к базе возьмёт соединение заново."""
    await db.commit()


async def get_db() -> AsyncSession:
    """Dependency to get database session"""
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


async def init_db():
    """Initialize database (run migrations)"""
    from alembic.config import Config
    from alembic import command
    import os

    # Get alembic config
    alembic_cfg = Config(os.path.join(os.path.dirname(__file__), '..', '..', 'alembic.ini'))

    # Run migrations to head
    command.upgrade(alembic_cfg, "head")
