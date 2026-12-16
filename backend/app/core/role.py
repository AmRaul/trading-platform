"""Роль процесса: all | trader | api | gateway (см. Settings.ROLE).

gateway — шлюз бирж (python -m app.gateway): держит ключ шифрования и выполняет для api всё,
где нужен ключ биржи. У api ключа шифрования нет."""
from app.core.config import settings

ROLES = ("all", "trader", "api", "gateway")


def role() -> str:
    r = (settings.ROLE or "all").lower()
    if r not in ROLES:
        raise ValueError(f"ROLE={settings.ROLE!r}: один из {ROLES}")
    return r


def runs_trader() -> bool:
    """В этом процессе живут движки ботов, планировщик и сторожа."""
    return role() in ("all", "trader")


def is_api_only() -> bool:
    return role() == "api"


def is_trader_only() -> bool:
    return role() == "trader"
