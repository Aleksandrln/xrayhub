"""Правила XrayHub (Route) → состояние sb-router (команда apply, docs/router.md) и правила портов групп в xray.

Цель правила — группа (её id), DIRECT или BLOCK. Через прокси роутер шлёт трафик группы по VLESS в хаб xray под её
пользователем, хаб ведёт его по правилам группы.

Правила адресов и сетей с via_ports действуют и на трафик портов групп — в xray (port_rule); правила приложений —
только в роутере: приложение видит только он.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from engine.singbox import rules
from engine.xray.config import PortRule

DIRECT, BLOCK = "direct", "block"  # цели правила, кроме группы


@dataclass
class Route:
    """Правило XrayHub. target — id группы, DIRECT или BLOCK. Условия — AND, значения внутри списка — OR; приложения
    с остальными условиями не сочетаются."""
    id: str
    target: str
    processes: list[str] = field(default_factory=list)  # имена exe, полные пути, папки с «\» на конце
    domains: list[str] = field(default_factory=list)    # суффиксы
    ip_cidr: list[str] = field(default_factory=list)
    ports: list[int | str] = field(default_factory=list)  # 443, "8000-9000"
    children: bool = False
    obey: bool = False  # правило предка с children важнее этого, кроме DIRECT


@dataclass(frozen=True)
class HubGroup:
    """Группа в хабе xray, как в команде apply: user — UUID пользователя хаба; rev другой — у неё сменился сервер,
    роутер закрывает её соединения; name — для лога."""
    user: str
    rev: int
    name: str = ""


def _goal(target: str) -> dict:
    return {"action": target} if target in (DIRECT, BLOCK) else {"action": "group", "group": target}


def _port_texts(r: Route, sep: str) -> list[str]:
    """«443», «8000<sep>9000». ValueError — неверный порт."""
    return [str(lo) if lo == hi else f"{lo}{sep}{hi}" for lo, hi in rules.port_ranges(r.ports)]


def _rule_spec(r: Route) -> dict:
    """ValueError — неверный порт."""
    out = {"id": r.id, **_goal(r.target)}
    if r.processes:
        return out | {"apps": r.processes, "children": r.children, "obey": r.obey}
    return out | {"domains": [d.strip() for d in r.domains], "cidrs": r.ip_cidr, "ports": _port_texts(r, ":")}


def router_state(routes: list[Route], others: str, groups: dict[str, HubGroup], hub_port: int,
                 protect: list[str]) -> dict:
    """others — цель «Все остальные»; groups — группы, чей сервер в ядре, по id; protect — имена exe, которые всегда
    идут напрямую (xray: иначе петля). ValueError — неверный порт в правиле."""
    return {"hub_port": hub_port, "groups": {g: asdict(h) for g, h in groups.items()},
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
        match["port"] = ",".join(_port_texts(r, "-"))
    return PortRule(match, r.target)
