"""Условия правил: проверка портов и адресов."""
from __future__ import annotations

import ipaddress

from common import loopback
from common.texts import T


def _one_port(s: str) -> int:
    if not s.isdigit() or not 1 <= int(s) <= loopback.MAX_PORT:
        raise ValueError(T.singbox.bad_port.format(port=s))
    return int(s)


def port_items(ports: list[int | str]) -> tuple[list[int], list[str]]:
    """Порты правила → (порты, диапазоны «8000:9000», «:1024», «1024:»). Диапазон в правиле — и через «-».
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
