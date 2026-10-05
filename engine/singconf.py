"""Конфиг sing-box (1.14): TUN перехватывает трафик, правила по приложениям раскладывают его
по локальным портам xray (outbound socks), direct или reject.

Порядок route.rules фиксирован: sniff → hijack-dns → свои процессы (xray, sing-box) в direct → правила
пользователя → остальное (default). Синтаксис — sing-box 1.14 (rule actions, DNS-серверы формата 1.12).
"""
from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field

from common import loopback

DIRECT, BLOCK = "direct", "block"
_TUN4, _TUN6 = "172.19.0.1/30", "fdfe:dcba:9876::1/126"
_LEVELS = {"debug": "debug", "info": "info", "warning": "warn", "error": "error"}  # xray → sing-box


@dataclass
class Route:
    """Правило sing-box. target — локальный порт xray (outbound socks), DIRECT или BLOCK.
    Условия — AND, значения внутри списка — OR; пустой список условием не считается."""
    target: int | str
    processes: list[str] = field(default_factory=list)  # имена exe или полные пути
    domains: list[str] = field(default_factory=list)    # суффиксы
    ip_cidr: list[str] = field(default_factory=list)
    ports: list[int | str] = field(default_factory=list)  # 443, "8000-9000"


def _outbound_tag(port: int) -> str:
    return f"port-{port}"


def _process_regex(proc: str) -> str:
    """Имя exe или путь → process_path_regex. Без учёта регистра: process_name в sing-box сравнивает
    имя точно, а Windows отдаёт его как есть («Telegram.exe»)."""
    esc = re.escape(proc.strip().strip('"'))
    return f"(?i)^{esc}$" if "/" in proc or "\\" in proc else f"(?i)(^|[\\\\/]){esc}$"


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


def _verdict(target: int | str) -> dict:
    if target == BLOCK:
        return {"action": "reject"}
    return {"action": "route", "outbound": DIRECT if target == DIRECT else _outbound_tag(target)}


def _sb_rule(r: Route) -> dict:
    """В одном правиле sing-box domain_suffix и ip_cidr объединяются через OR, поэтому при обоих
    условиях ip_cidr уходит во вложенное правило logical and."""
    main, extra = {}, []
    if r.processes:
        main["process_path_regex"] = [_process_regex(p) for p in r.processes]
    if r.domains:
        main["domain_suffix"] = r.domains
    if r.ip_cidr:
        if r.domains:
            extra.append({"ip_cidr": r.ip_cidr})
        else:
            main["ip_cidr"] = r.ip_cidr
    port, port_range = port_items(r.ports)
    if port:
        main["port"] = port
    if port_range:
        main["port_range"] = port_range
    if extra:
        main = {"type": "logical", "mode": "and", "rules": [main, *extra]}
    return main | _verdict(r.target)


def config(routes: list[Route], default: int | str, protect: list[str], api_port: int, secret: str,
           loglevel: str = "warning", ipv6: bool = True) -> dict:
    """protect — имена exe, которые всегда идут в direct (xray и сам sing-box: иначе петля).
    default — трафик без правил: локальный порт, DIRECT или BLOCK. ipv6 — адрес IPv6 у TUN: при выключенном в системе
    IPv6 sing-box с ним не запускается (add address: operation not supported)."""
    ports = sorted({t for t in [*(r.target for r in routes), default] if isinstance(t, int)})
    rules = [
        {"action": "sniff"},
        {"protocol": "dns", "action": "hijack-dns"},
        {"process_path_regex": [_process_regex(p) for p in protect], "action": "route", "outbound": DIRECT},
        *(_sb_rule(r) for r in routes),
    ]
    if default == BLOCK:
        rules.append({"action": "reject"})  # final — только outbound, block-outbound в 1.13 удалён
    level = _LEVELS.get(loglevel)
    return {
        "log": {"level": level} if level else {"disabled": True},
        "dns": {"servers": [{"type": "local", "tag": "local"}]},
        "inbounds": [{
            "type": "tun", "tag": "tun-in", "address": [_TUN4, _TUN6] if ipv6 else [_TUN4],
            "auto_route": True, "strict_route": True, "stack": "mixed",
        }],
        "outbounds": [
            *({"type": "socks", "tag": _outbound_tag(p), "server": loopback.HOST, "server_port": p, "version": "5"}
              for p in ports),
            {"type": "direct", "tag": DIRECT},
        ],
        "route": {"auto_detect_interface": True, "find_process": True, "rules": rules,
                  "final": _outbound_tag(default) if isinstance(default, int) else DIRECT},
        "experimental": {"clash_api": {"external_controller": loopback.addr(api_port), "secret": secret}},
    }
