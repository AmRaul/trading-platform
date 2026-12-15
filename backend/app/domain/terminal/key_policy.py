"""Какие ключи бирж kandle принимает (TODO/12, «Ключи пользователей»).

Ключ хранится на сервере. Если его украдут (взлом сервера или базы), вред должен быть ограничен:
- без права вывода — деньги со счёта не вывести, только торговать;
- ключ, которым можно торговать, привязан к IP — с чужого адреса он не работает.
Ключ «только чтение» к IP привязывать не обязательно: с ним нельзя ни торговать, ни выводить.

Привязку к НАШЕМУ IP отдельно проверять не нужно: проверочный запрос идёт с сервера,
и если ключ привязан к чужому адресу, биржа этот запрос не пропустит.

Форматы ответов:
- Bybit GET /v5/user/query-api → result: readOnly (0/1), ips [..], permissions {Wallet: [.., "Withdraw"]}
- Bitget классический счёт GET /api/v2/spot/account/info → data: ips "a,b", authorities ["coow", "wwow", ..]
- Bitget UTA GET /api/v3/account/info → data: ips "a,b", permType, permissions ["uta_trade", "withdraw", ..]
"""
from typing import Dict, Iterable, List, Optional

# Bitget, классический счёт: права «чтение и запись» (двухбуквенный раздел + ow / w)
BITGET_WRITE = {"coow", "cpow", "stow", "smow", "ttow", "wtow", "wwow", "chow", "p2p", "pllw", "taxw"}
BITGET_WITHDRAW = "wwow"


def withdraw_problem() -> str:
    return "У ключа есть право вывода средств. Создайте на бирже ключ без вывода (только торговля)"


def ip_problem(server_ip: str = "") -> str:
    where = f"IP сервера kandle: {server_ip}" if server_ip else "IP сервера kandle"
    return f"Ключ с правом торговли не привязан к IP. В настройках ключа на бирже укажите {where}"


def ip_bound(ips) -> bool:
    """ips — список или строка через запятую. Пусто или «*» — без привязки."""
    if ips is None:
        return False
    items: Iterable[str] = ips.split(",") if isinstance(ips, str) else ips
    cleaned = [str(i).strip() for i in items if str(i).strip()]
    return bool(cleaned) and "*" not in cleaned


def bybit_problems(info: Dict, server_ip: str = "") -> List[str]:
    """info — result ответа /v5/user/query-api."""
    problems = []
    wallet = (info.get("permissions") or {}).get("Wallet") or []
    if "Withdraw" in wallet:
        problems.append(withdraw_problem())
    if info.get("readOnly") != 1 and not ip_bound(info.get("ips")):
        problems.append(ip_problem(server_ip))
    return problems


def bitget_problems(data: Dict, server_ip: str = "") -> List[str]:
    """data — из /api/v2/spot/account/info (authorities) или /api/v3/account/info (permissions, permType)."""
    problems = []
    if "authorities" in data:
        auth = set(data.get("authorities") or [])
        can_withdraw = BITGET_WITHDRAW in auth
        can_write = bool(auth & BITGET_WRITE)
    else:
        perms = set(data.get("permissions") or [])
        can_withdraw = "withdraw" in perms
        can_write = data.get("permType") != "read-only"
    if can_withdraw:
        problems.append(withdraw_problem())
    if can_write and not ip_bound(data.get("ips")):
        problems.append(ip_problem(server_ip))
    return problems


def summary(problems: List[str], error: Optional[str] = None) -> Optional[str]:
    """Текст отказа или None, если ключ подходит."""
    if error:
        return f"Не удалось проверить права ключа: {error}"
    return "; ".join(problems) or None
