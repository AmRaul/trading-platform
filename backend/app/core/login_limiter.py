"""Ограничение попыток входа против подбора пароля: MAX_FAILURES неудачных попыток за
WINDOW_SEC по паре (IP, логин) — дальше 429 до конца окна. В памяти процесса (бэкенд один)."""
import time
from typing import Dict, List, Optional, Tuple

MAX_FAILURES = 10
WINDOW_SEC = 15 * 60

_failures: Dict[Tuple[str, str], List[float]] = {}


def _recent(key: Tuple[str, str], now: float) -> List[float]:
    hits = [t for t in _failures.get(key, []) if now - t < WINDOW_SEC]
    if hits:
        _failures[key] = hits
    else:
        _failures.pop(key, None)
    return hits


def retry_after(ip: str, username: str, now: Optional[float] = None) -> Optional[int]:
    """Сколько секунд ждать, если попытки исчерпаны; None — можно пробовать."""
    now = now or time.time()
    hits = _recent((ip, username.lower()), now)
    if len(hits) < MAX_FAILURES:
        return None
    return int(WINDOW_SEC - (now - hits[0])) + 1


def failed(ip: str, username: str, now: Optional[float] = None) -> None:
    _failures.setdefault((ip, username.lower()), []).append(now or time.time())


def succeeded(ip: str, username: str) -> None:
    _failures.pop((ip, username.lower()), None)


def reset() -> None:
    _failures.clear()
    _registrations.clear()


# ---------- регистрация ----------
# Заявки ждут одобрения админа, но каждая — строка в базе, хеш bcrypt (нагрузка на CPU)
# и сообщение админу в Telegram. С одного IP — не больше REGISTER_MAX за REGISTER_WINDOW_SEC.

REGISTER_MAX = 5
REGISTER_WINDOW_SEC = 60 * 60

_registrations: Dict[str, List[float]] = {}


def register_retry_after(ip: str, now: Optional[float] = None) -> Optional[int]:
    """Сколько секунд ждать до следующей попытки регистрации с этого IP; None — можно."""
    now = now or time.time()
    hits = [t for t in _registrations.get(ip, []) if now - t < REGISTER_WINDOW_SEC]
    if hits:
        _registrations[ip] = hits
    else:
        _registrations.pop(ip, None)
    if len(hits) < REGISTER_MAX:
        return None
    return int(REGISTER_WINDOW_SEC - (now - hits[0])) + 1


def register_attempt(ip: str, now: Optional[float] = None) -> None:
    _registrations.setdefault(ip, []).append(now or time.time())
