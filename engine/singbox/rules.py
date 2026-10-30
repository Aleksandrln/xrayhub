"""Условия правил в синтаксисе sing-box (headless rules: rule-set, route.rules) и их проверка для открытого
соединения по metadata Clash API."""
from __future__ import annotations

import ipaddress
import re

MATCH_ALL = {"network": ["tcp", "udp", "icmp"]}  # условие правила без условий
_OWNER = re.compile(r" \([^()]*\)$")  # « (user)» в processPath Clash API (Linux)


def _process_regex(proc: str) -> str:
    """Имя exe или путь → process_path_regex. Без учёта регистра: process_name в sing-box сравнивает
    имя точно, а Windows отдаёт его как есть («Telegram.exe»)."""
    esc = re.escape(proc.strip().strip('"'))
    return f"(?i)^{esc}$" if "/" in proc or "\\" in proc else f"(?i)(^|[\\\\/]){esc}$"


def process_rule(procs: list[str]) -> dict:
    return {"process_path_regex": [_process_regex(p) for p in procs]}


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
            raise ValueError(f"неверный диапазон портов: {p}")
        ranges.append(f"{'' if a is None else a}:{'' if b is None else b}")
    return single, ranges


def _one_port(s: str) -> int:
    if not s.isdigit() or not 1 <= int(s) <= 65535:
        raise ValueError(f"неверный порт: {s}")
    return int(s)


def check_cidr(values: list[str]) -> None:
    """ValueError — не IP и не подсеть."""
    for v in values:
        try:
            ipaddress.ip_network(v, strict=False)
        except ValueError as e:
            raise ValueError(f"неверный IP или подсеть: {v}") from e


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


def _suffix(host: str, d: str) -> bool:
    """domain_suffix sing-box: «a.com» — сам домен и поддомены, «.a.com» — только поддомены."""
    d = d.lower()
    return host.endswith(d) if d.startswith(".") else host == d or host.endswith("." + d)


def _in_cidr(ip: str, nets: list[str]) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(addr in ipaddress.ip_network(n, strict=False) for n in nets)


def _in_range(port: int, ranges: list[str]) -> bool:
    bounds = [r.split(":") for r in ranges]
    return any(int(lo or 1) <= port <= int(hi or 65535) for lo, hi in bounds)


_ITEMS = {  # поле условия (conditions) → проверка по metadata соединения Clash API
    "process_path_regex": lambda v, m: any(re.search(p, _OWNER.sub("", m.get("processPath", ""))) for p in v),
    "domain_suffix": lambda v, m: bool(host := (m.get("host") or "").lower()) and any(_suffix(host, d) for d in v),
    "ip_cidr": lambda v, m: _in_cidr(m.get("destinationIP", ""), v),
    "port": lambda v, m: int(m.get("destinationPort") or 0) in v,
    "port_range": lambda v, m: _in_range(int(m.get("destinationPort") or 0), v),
    "network": lambda v, m: m.get("network") in v,
}


def matches(rule: dict, meta: dict) -> bool:
    """Условие из conditions для соединения: поля — AND, значения поля — OR."""
    if rule.get("type") == "logical":
        return all(matches(r, meta) for r in rule["rules"])
    return all(_ITEMS[k](v, meta) for k, v in rule.items())
