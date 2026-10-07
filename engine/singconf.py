"""Конфиг sing-box (1.14): TUN перехватывает трафик, правила по приложениям раскладывают его
по локальным портам xray (outbound socks), direct или reject.

DNS — FakeIP (_dns): домен резолвится по маршруту приложения, а не там, куда шлёт запросы служба DNS Windows.

Порядок route.rules фиксирован: sniff → hijack-dns → свои процессы (xray, sing-box) в direct → правила
пользователя → остальное (default). Синтаксис — sing-box 1.14 (rule actions, DNS-серверы формата 1.12).

У правила с id свой outbound «rule-<id>» (socks на порт или direct): Clash API отдаёт тег в chains соединения,
по нему находится правило. Без id — общий outbound цели (port-<порт>, direct).
"""
from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field

from common import loopback

DIRECT, BLOCK = "direct", "block"
RULE_TAG = "rule-"  # начало тега outbound правила: «rule-<id>»
_TUN4, _TUN6 = "172.19.0.1/30", "fdfe:dcba:9876::1/126"
IPV6_ROUTE, IPV6_LOCAL, IPV6_OFF = "route", "local", "off"  # IPv6 у TUN: адрес и маршруты, только адрес, нет
_FAKE4, _FAKE6 = "198.18.0.0/15", "fc00::/18"
CACHE_FILE = "cache.db"  # рядом с конфигом (sing-box запускается с -D каталог конфига): соответствие FakeIP → домен
# Домены с настоящими адресами: локальные имена и проверка интернета Windows (NCSI сверяет адрес dns.msftncsi.com).
_REAL_SUFFIXES = ["lan", "local", "localdomain", "home.arpa", "internal", "msftncsi.com", "msftconnecttest.com"]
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
    id: str = ""  # id правила XrayHub: тег outbound — «rule-<id>»


def _outbound_tag(port: int) -> str:
    return f"port-{port}"


def _rule_tag(rule_id: str) -> str:
    return f"{RULE_TAG}{rule_id}"


def _tag(target: int | str, rule_id: str) -> str:
    """Outbound цели (не BLOCK): своё у правила с id, иначе общее."""
    return _rule_tag(rule_id) if rule_id else DIRECT if target == DIRECT else _outbound_tag(target)


def _outbound(tag: str, target: int | str) -> dict:
    if target == DIRECT:
        return {"type": "direct", "tag": tag}
    return {"type": "socks", "tag": tag, "server": loopback.HOST, "server_port": target, "version": "5"}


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


def _verdict(target: int | str, rule_id: str = "") -> dict:
    if target == BLOCK:
        return {"action": "reject"}
    return {"action": "route", "outbound": _tag(target, rule_id)}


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
    return main | _verdict(r.target, r.id)


def config(routes: list[Route], default: int | str, protect: list[str], api_port: int, secret: str,
           loglevel: str = "warning", ipv6: str = IPV6_ROUTE, default_id: str = "") -> dict:
    """protect — имена exe, которые всегда идут в direct (xray и сам sing-box: иначе петля).
    default — трафик без правил: локальный порт, DIRECT или BLOCK; default_id — id его правила (тег outbound).
    ipv6 — IPV6_ROUTE (у системы есть маршрут IPv6 в интернет), IPV6_LOCAL (стек есть, маршрута нет), IPV6_OFF.
    DNS — см. _dns: домен резолвится там, куда правило отправляет соединение приложения."""
    targets = [(r.target, r.id) for r in routes] + [(default, default_id)]
    outbounds = {_tag(t, i): _outbound(_tag(t, i), t) for t, i in targets if t != BLOCK}
    outbounds.pop(DIRECT, None)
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
        "dns": _dns(ipv6),
        "inbounds": [_tun(ipv6)],
        "outbounds": [*outbounds.values(), _outbound(DIRECT, DIRECT)],
        "route": {"auto_detect_interface": True, "find_process": True, "rules": rules,
                  "final": DIRECT if default == BLOCK else _tag(default, default_id),
                  "default_domain_resolver": "local"},
        "experimental": {"clash_api": {"external_controller": loopback.addr(api_port), "secret": secret},
                         "cache_file": {"enabled": True, "path": CACHE_FILE, "store_fakeip": True}},
    }


def _tun(ipv6: str) -> dict:
    """Адрес IPv6 нужен и без маршрута IPv6: без него strict_route в Windows запрещает фильтром WFP весь IPv6,
    включая ::1 (localhost). Без маршрута IPv6 в TUN не идёт: direct его не дозвонится, приложение увидело бы
    сброс вместо «сеть недоступна» и не перешло бы на IPv4. С выключенным IPv6 адрес IPv6 не даёт запустить
    sing-box."""
    tun = {"type": "tun", "tag": "tun-in", "address": [_TUN4] if ipv6 == IPV6_OFF else [_TUN4, _TUN6],
           "auto_route": True, "strict_route": True, "stack": "mixed"}
    if ipv6 == IPV6_LOCAL:
        tun["route_exclude_address"] = ["::/0"]
    return tun


def _dns(ipv6: str) -> dict:
    """Запросы приходят от службы DNS Windows (svchost), не от приложения, поэтому адрес — FakeIP: соединение
    приложения на него sing-box сопоставляет с доменом и отправляет по правилу приложения. Через порт xray уходит
    домен, его резолвит сервер прокси; напрямую — системный DNS из sing-box (default_domain_resolver). Записи HTTPS
    (браузеры) — пустые: иначе они ушли бы напрямую. Соответствие FakeIP → домен хранится в cache_file: после
    перезапуска sing-box адреса из кэша DNS приложений остаются верными."""
    fake = {"type": "fakeip", "tag": "fakeip", "inet4_range": _FAKE4}
    types = ["A"]
    rules: list[dict] = [{"domain_suffix": _REAL_SUFFIXES, "domain_regex": [r"^[^.]+$"], "server": "local"}]
    if ipv6 == IPV6_ROUTE:
        fake["inet6_range"] = _FAKE6
        types.append("AAAA")
    else:
        rules.append({"query_type": ["AAAA"], "action": "predefined", "rcode": "NOERROR"})
    rules += [{"query_type": ["HTTPS", "SVCB"], "action": "predefined", "rcode": "NOERROR"},
              {"query_type": types, "server": "fakeip"}]
    dns = {"servers": [{"type": "local", "tag": "local"}, fake], "rules": rules, "final": "local"}
    if ipv6 != IPV6_ROUTE:
        dns["strategy"] = "ipv4_only"  # IPv6 не маршрутизируется: direct резолвит только IPv4
    return dns

