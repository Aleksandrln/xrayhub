"""Подходит ли открытое соединение (metadata Clash API) под условия правила (rules.conditions) — так, как проверил бы
sing-box. Поля — только те, что строит conditions."""
from __future__ import annotations

import ipaddress
import re

_PATH_USER = re.compile(r" \([^()\\/]*\)$")  # Clash API дописывает к processPath пользователя, если знает его

type Verdict = bool | None  # None — по данным соединения не проверить


def _and(verdicts: list[Verdict]) -> Verdict:
    return False if False in verdicts else None if None in verdicts else True


def _or(verdicts: list[Verdict]) -> Verdict:
    return True if True in verdicts else None if None in verdicts else False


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


def _exe_path(meta: dict) -> str:
    """Путь exe соединения; '' — процесс не найден."""
    return _PATH_USER.sub("", meta.get("processPath") or "")


def process_name(meta: dict) -> str:
    """Имя exe соединения в нижнем регистре; '' — процесс не найден."""
    return re.split(r"[\\/:]", _exe_path(meta))[-1].lower()


def _process(patterns: list[str], meta: dict) -> Verdict:
    path = _exe_path(meta)
    return any(re.search(p, path) for p in patterns) if path else None


def _by_address(rule: dict, meta: dict) -> list[Verdict]:
    host = meta.get("host") or ""
    out = []
    if domains := rule.get("domain_suffix"):
        out.append(any(_domain_suffix(d, host) for d in domains) if host else False)
    if cidrs := rule.get("ip_cidr"):
        out.append(_ip_in(meta.get("destinationIP") or "", cidrs))
    return out


def _by_port(rule: dict, meta: dict) -> list[Verdict]:
    port = int(meta.get("destinationPort") or 0)
    out = []
    if items := rule.get("port"):
        out.append(port in items)
    if ranges := rule.get("port_range"):
        out.append(any(_in_range(port, r) for r in ranges))
    return out


def _rule_matches(rule: dict, meta: dict) -> Verdict:
    """Группы полей — AND, внутри группы (адрес: domain_suffix, ip_cidr; порт: port, port_range) и внутри поля — OR."""
    if rule.get("type") == "logical":
        return _and([_rule_matches(r, meta) for r in rule["rules"]])
    checks = [_or(group) for group in (_by_address(rule, meta), _by_port(rule, meta)) if group]
    if patterns := rule.get("process_path_regex"):
        checks.append(_process(patterns, meta))
    if networks := rule.get("network"):
        checks.append(meta.get("network", "tcp") in networks)
    return _and(checks)


def matches(conds: list[dict], meta: dict) -> Verdict:
    """Условия правила — OR правил списка. None — не проверить: нет пути процесса (sing-box его не нашёл) или адреса."""
    return _or([_rule_matches(r, meta) for r in conds])
