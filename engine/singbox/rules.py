"""Условия правил в синтаксисе sing-box (headless rules: rule-set, route.rules) и их проверка по соединению
Clash API."""
from __future__ import annotations

import ipaddress
import re

from common import loopback
from common.texts import T

MATCH_ALL = {"network": ["tcp", "udp", "icmp"]}  # условие правила без условий
_PATH_USER = re.compile(r" \([^()\\/]*\)$")  # Clash API дописывает к processPath пользователя, если знает его


def _process_regex(proc: str) -> str:
    """Имя exe или путь → process_path_regex. Без учёта регистра: process_name в sing-box сравнивает
    имя точно, а Windows отдаёт его как есть («Telegram.exe»)."""
    esc = re.escape(proc.strip().strip('"'))
    return f"(?i)^{esc}$" if "/" in proc or "\\" in proc else f"(?i)(^|[\\\\/]){esc}$"


def process_rule(procs: list[str]) -> dict:
    return {"process_path_regex": [_process_regex(p) for p in procs]}


def _one_port(s: str) -> int:
    if not s.isdigit() or not 1 <= int(s) <= loopback.MAX_PORT:
        raise ValueError(T.singbox.bad_port.format(port=s))
    return int(s)


def port_items(ports: list[int | str]) -> tuple[list[int], list[str]]:
    """Порты правила → (port, port_range) sing-box. Диапазон: «8000-9000», «8000:9000», «:1024», «1024:».
    ValueError — неверный порт."""
    single, ranges = [], []
    for p in ports:
        s = str(p).strip().replace("-", ":")
        if ":" not in s:
            single.append(_one_port(s))
            continue
        lo, hi = s.split(":", 1)
        a, b = _one_port(lo) if lo else None, _one_port(hi) if hi else None
        if a is None and b is None or a is not None and b is not None and a > b:
            raise ValueError(T.singbox.bad_range.format(ports=p))
        ranges.append(f"{'' if a is None else a}:{'' if b is None else b}")
    return single, ranges


def check_cidr(values: list[str]) -> None:
    """ValueError — не IP и не подсеть."""
    for v in values:
        try:
            ipaddress.ip_network(v, strict=False)
        except ValueError as e:
            raise ValueError(T.singbox.bad_ip.format(ip=v)) from e


def conditions(processes: list[str], domains: list[str], ip_cidr: list[str], ports: list[int | str]) -> list[dict]:
    """Условия правила (AND, значения внутри списка — OR, пустой список условием не считается) → headless rules.
    В одном правиле sing-box domain_suffix и ip_cidr объединяются через OR, поэтому при обоих ip_cidr уходит
    во вложенное правило logical and. Без условий — MATCH_ALL."""
    main, extra = process_rule(processes) if processes else {}, []
    if domains:
        main["domain_suffix"] = domains
    if ip_cidr:
        if domains:
            extra.append({"ip_cidr": ip_cidr})
        else:
            main["ip_cidr"] = ip_cidr
    port, port_range = port_items(ports)
    if port:
        main["port"] = port
    if port_range:
        main["port_range"] = port_range
    if extra:
        main = {"type": "logical", "mode": "and", "rules": [main, *extra]}
    return [main or MATCH_ALL]


type Verdict = bool | None  # None — по данным соединения не проверить


def _and(verdicts: list[Verdict]) -> Verdict:
    return False if False in verdicts else None if None in verdicts else True


def _domain_suffix(suffix: str, host: str) -> bool:
    """Как domain_suffix sing-box: «example.com» — сам домен и поддомены, «.example.com» — только поддомены."""
    host, suffix = host.lower().rstrip("."), suffix.lower()
    return host.endswith(suffix) if suffix.startswith(".") else host == suffix or host.endswith("." + suffix)


def _in_range(port: int, item: str) -> bool:
    lo, hi = item.split(":", 1)
    return (not lo or port >= int(lo)) and (not hi or port <= int(hi))


def _ip_in(ip: str, cidrs: list[str]) -> Verdict:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return None
    return any(addr in ipaddress.ip_network(c, strict=False) for c in cidrs)


def _or(verdicts: list[Verdict]) -> Verdict:
    return True if True in verdicts else None if None in verdicts else False


def _rule_matches(rule: dict, meta: dict) -> Verdict:
    """Как правило sing-box: группы полей — AND, внутри группы (адрес: domain_suffix, ip_cidr; порт: port,
    port_range) и внутри поля — OR. Поля — только те, что строит conditions."""
    if rule.get("type") == "logical":
        return _and([_rule_matches(r, meta) for r in rule["rules"]])
    port = int(meta.get("destinationPort") or 0)
    host = meta.get("host") or ""
    addr, ports, checks = [], [], []
    if pats := rule.get("process_path_regex"):
        path = _PATH_USER.sub("", meta.get("processPath") or "")
        checks.append(any(re.search(p, path) for p in pats) if path else None)
    if domains := rule.get("domain_suffix"):
        addr.append(any(_domain_suffix(d, host) for d in domains) if host else False)
    if cidrs := rule.get("ip_cidr"):
        addr.append(_ip_in(meta.get("destinationIP") or "", cidrs))
    if items := rule.get("port"):
        ports.append(port in items)
    if ranges := rule.get("port_range"):
        ports.append(any(_in_range(port, r) for r in ranges))
    if networks := rule.get("network"):
        checks.append(meta.get("network", "tcp") in networks)
    return _and(checks + [_or(g) for g in (addr, ports) if g])


def matches(conds: list[dict], meta: dict) -> Verdict:
    """Подходит ли соединение (metadata Clash API) под условия правила (conditions: OR правил списка). None —
    не проверить: нет пути процесса (sing-box его не нашёл) или адреса."""
    return _or([_rule_matches(r, meta) for r in conds])
