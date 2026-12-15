"""Условия правил в синтаксисе sing-box (headless rules: rule-set, route.rules)."""
from __future__ import annotations

import ipaddress
import re

from common import loopback
from common.texts import T

MATCH_ALL = {"network": ["tcp", "udp", "icmp"]}  # условие правила без условий


def _process_regex(proc: str) -> str:
    """Имя exe или путь → process_path_regex. Без учёта регистра: process_name в sing-box сравнивает
    имя точно, а Windows отдаёт его как есть («Telegram.exe»)."""
    esc = re.escape(proc.strip().strip('"'))
    return f"(?i)^{esc}$" if "/" in proc or "\\" in proc else f"(?i)(^|[\\\\/]){esc}$"


def process_rule(procs: list[str]) -> dict:
    return {"process_path_regex": [_process_regex(p) for p in procs]}


def names_rule(names: list[str]) -> dict:
    """Непустой список имён exe — одним выражением (без учёта регистра): sing-box проверяет его у каждого
    соединения, сотни отдельных выражений были бы медленнее. Перед именем — начало, разделитель пути или «:»:
    процесс System (PID 4) sing-box в Windows называет «:System»."""
    return {"process_path_regex": [f"(?i)(^|[\\\\/:])({'|'.join(re.escape(n) for n in names)})$"]}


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
