"""Правила XrayHub (Route) → состояние sb-router (команда apply, docs/router.md) и правила портов групп в xray.

Цель правила — группа (её id), DIRECT или BLOCK. Через прокси роутер шлёт трафик группы по VLESS в хаб xray под её
пользователем, хаб ведёт его по правилам группы.

Правила адресов и сетей с via_ports действуют и на трафик портов групп — в xray (port_rule); правила приложений —
только в роутере: приложение видит только он.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from common import loopback
from engine.singbox import rules
from engine.xray.config import PortRule

DIRECT, BLOCK = "direct", "block"  # цели правила, кроме группы


@dataclass
class Route:
    """Правило XrayHub. target — id группы, DIRECT или BLOCK. Условия — AND, значения внутри списка — OR; приложения
    с остальными условиями не сочетаются."""
    id: str
    target: str
    processes: list[str] = field(default_factory=list)  # имена exe или полные пути
    domains: list[str] = field(default_factory=list)    # суффиксы
    ip_cidr: list[str] = field(default_factory=list)
    ports: list[int | str] = field(default_factory=list)  # 443, "8000-9000"
    children: bool = False
    override: bool = False  # вместе с children: и потомкам со своим правилом


@dataclass(frozen=True)
class HubGroup:
    """Группа в хабе xray. rev другой — у неё сменился сервер: роутер закрывает её соединения. name — для лога."""
    user_id: str
    rev: int
    name: str = ""


def _goal(target: str) -> dict:
    return {"action": target} if target in (DIRECT, BLOCK) else {"action": "group", "group": target}


def _rule_spec(r: Route) -> dict:
    """ValueError — неверный порт."""
    out = {"id": r.id, **_goal(r.target)}
    if r.processes:
        return out | {"apps": r.processes, "children": r.children, "override": r.children and r.override}
    single, ranges = rules.port_items(r.ports)
    return out | {"domains": [d.strip() for d in r.domains], "cidrs": r.ip_cidr, "ports": [*map(str, single), *ranges]}


def router_state(routes: list[Route], others: str, groups: dict[str, HubGroup], hub_port: int,
                 protect: list[str]) -> dict:
    """others — цель «Все остальные»; groups — группы, чей сервер в ядре, по id; protect — имена exe, которые всегда
    идут напрямую (xray: иначе петля). ValueError — неверный порт в правиле."""
    return {"hub_port": hub_port, "groups": {g: {"name": h.name, "user": h.user_id, "rev": h.rev}
                                             for g, h in groups.items()},
            "protect": protect, "rules": [_rule_spec(r) for r in routes], "others": _goal(others)}


def _xray_domain(d: str) -> str:
    """Суффикс как в domain_suffix sing-box: «example.com» — домен и поддомены, «.example.com» — только поддомены."""
    d = d.strip().lower()
    return f"regexp:\\.{re.escape(d[1:])}$" if d.startswith(".") else f"domain:{d}"


def port_rule(r: Route) -> PortRule | None:
    """Правило для портов групп в xray: без приложений и с условием, иначе None. Поля xray — AND, как и условия
    правила; IP, как и в sing-box, срабатывает только на соединения по IP (domainStrategy AsIs), домен у соединения
    по IP — из sniffing входа хаба. ValueError — неверный порт."""
    if r.processes or not (r.domains or r.ip_cidr or r.ports):
        return None
    match: dict = {}
    if r.domains:
        match["domain"] = [_xray_domain(d) for d in r.domains]
    if r.ip_cidr:
        match["ip"] = list(r.ip_cidr)
    if r.ports:
        single, ranges = rules.port_items(r.ports)
        match["port"] = ",".join([str(p) for p in single] + [
            f"{lo or 1}-{hi or loopback.MAX_PORT}" for lo, hi in (x.split(":") for x in ranges)])
    return PortRule(match, r.target)
