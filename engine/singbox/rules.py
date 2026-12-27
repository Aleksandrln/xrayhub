"""Условия правил: проверка портов и адресов."""
from __future__ import annotations

import ipaddress

from common import loopback
from common.texts import T


def _port(s: str, empty: int = 0) -> int:
    """empty — порт вместо пустой строки."""
    if not s and empty:
        return empty
    if not s.isdigit() or not 1 <= int(s) <= loopback.MAX_PORT:
        raise ValueError(T.singbox.bad_port.format(port=s))
    return int(s)


def port_ranges(ports: list[int | str]) -> list[tuple[int, int]]:
    """Порты правила → диапазоны (от, до), у одного порта концы равны. В правиле — 443, «8000-9000», «8000:9000»,
    «:1024», «1024:». ValueError — неверный порт."""
    out = []
    for p in ports:
        lo, colon, hi = str(p).strip().replace("-", ":").partition(":")
        if not colon:
            out.append((_port(lo), _port(lo)))
            continue
        a, b = _port(lo, 1), _port(hi, loopback.MAX_PORT)
        if not lo and not hi or a > b:
            raise ValueError(T.singbox.bad_range.format(ports=p))
        out.append((a, b))
    return out


def check_cidr(values: list[str]) -> None:
    """ValueError — не IP и не подсеть."""
    for v in values:
        try:
            ipaddress.ip_network(v, strict=False)
        except ValueError as e:
            raise ValueError(T.singbox.bad_ip.format(ip=v)) from e
