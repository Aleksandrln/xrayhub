"""План маршрутизации по приложениям: правила XrayHub (Route) → слоты раскладки sing-box и пользователи хаба xray.

Цель правила — группа (её id), DIRECT или BLOCK. Через прокси sing-box шлёт трафик слота по VLESS в хаб xray
с пользователем слота, хаб ведёт его по правилам группы.

Правила адресов и сетей с via_ports действуют и на трафик портов групп — в xray (port_rule); правила приложений —
только в sing-box: приложение видит только он.

Правила занимают слоты с промежутками: вставка, удаление и перенос правила затрагивают только его слоты.
Не хватило места — новая раскладка (новый gen), sing-box перезапускается с новым конфигом.
"""
from __future__ import annotations

import re
import secrets
from dataclasses import dataclass, field
from functools import cached_property

from common import loopback
from engine.singbox import rules
from engine.xray.config import PortRule
from engine.singbox.layout import OTHERS, Layout, Slot, slot_user

DIRECT, BLOCK = "direct", "block"  # цели правила, кроме группы
_MIN_SLOTS = 16
_STEP = 2  # промежуток между правилами новой раскладки: место для вставки


def is_group(target: str) -> bool:
    """Цель правила — id группы, не DIRECT и не BLOCK."""
    return target not in (DIRECT, BLOCK)


@dataclass
class Route:
    """Правило XrayHub для sing-box. target — id группы, DIRECT или BLOCK.
    Условия — AND, значения внутри списка — OR; пустой список условием не считается."""
    target: str
    processes: list[str] = field(default_factory=list)  # имена exe или полные пути
    domains: list[str] = field(default_factory=list)    # суффиксы
    ip_cidr: list[str] = field(default_factory=list)
    ports: list[int | str] = field(default_factory=list)  # 443, "8000-9000"
    id: str = ""  # id правила XrayHub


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


@dataclass(frozen=True)
class Entry:
    """Правило в слоте: условия (headless rules sing-box) и цель."""
    rule_id: str
    rules: list[dict]
    target: str


@dataclass(frozen=True)
class Plan:
    layout: Layout
    entries: dict[Slot, Entry]  # OTHERS — всегда

    @property
    def app_rules(self) -> dict[str, str]:
        """Правила приложений через прокси: пользователь слота в хабе xray → id группы. У слота без группы
        пользователя нет: хаб его отклоняет (блокировка)."""
        return {slot_user(s): e.target for s, e in self.entries.items() if is_group(e.target)}

    @cached_property
    def targets(self) -> dict[str, str]:
        """id правила → цель."""
        return {e.rule_id: e.target for e in self.entries.values()}

    def entry_of(self, chains: list[str]) -> Entry | None:
        """Правило соединения по chains Clash API; None — не правило."""
        return self.entries.get(self.layout.slot_of(chains))


def _capacity(n: int) -> int:
    size = _MIN_SLOTS
    while size < _STEP * (n + 1):
        size *= 2
    return size


def _spread(ids: list[str]) -> dict[str, int]:
    """Новая раскладка: через _STEP, первый слот свободен — для вставки в начало."""
    return {rid: _STEP * i + 1 for i, rid in enumerate(ids)}


def _kept(ids: list[str], old: dict[str, int]) -> set[str]:
    """Наибольший набор правил, чьи прежние слоты в новом порядке идут по возрастанию: они остаются на месте."""
    seq = [(old[r], r) for r in ids if r in old]
    best: list[list[str]] = []
    for i, (slot, rid) in enumerate(seq):
        prev = max((best[j] for j in range(i) if seq[j][0] < slot), key=len, default=[])
        best.append([*prev, rid])
    return set(max(best, key=len, default=[]))


def _assign(ids: list[str], old: dict[str, int], slots: int) -> dict[str, int] | None:
    """Слоты правил в порядке ids: правила из old по возможности остаются на месте, остальные — в промежутки.
    None — промежутка не хватило."""
    kept = _kept(ids, old)
    out: dict[str, int] = {}
    lo = -1
    for i, rid in enumerate(ids):
        if rid in kept:
            lo = out[rid] = old[rid]
            continue
        hi = next((old[r] for r in ids[i + 1:] if r in kept), slots)
        if hi - lo < 2:
            return None
        lo = out[rid] = min(lo + _STEP, hi - 1) if hi == slots else (lo + hi) // 2
    return out


class Planner:
    """Раскладка и слоты правил между планами."""

    def __init__(self) -> None:
        self._layout: Layout | None = None
        self._slots: dict[str, int] = {}  # id правила → слот в _layout
        self.current: Plan | None = None

    def plan(self, routes: list[Route], default: Route, hub_port: int, hub_secret: str) -> Plan:
        """default — «Все остальные»: его цель и id, условия не учитываются. ids правил уникальны. hub_port,
        hub_secret — хаб xray (адрес и UUID пользователей в конфиге sing-box): другие — новая раскладка."""
        ids = [r.id for r in routes]
        lay = self._layout
        fits = lay and (lay.upstream_port, lay.upstream_secret) == (hub_port, hub_secret)
        slots = _assign(ids, self._slots, lay.slots) if fits else None
        if slots is None:
            self._layout = Layout(_capacity(len(ids)), secrets.token_hex(3), hub_port, hub_secret)
            slots = _spread(ids)
        self._slots = slots
        entries: dict[Slot, Entry] = {
            slots[r.id]: Entry(r.id, rules.conditions(r.processes, r.domains, r.ip_cidr, r.ports), r.target)
            for r in routes}
        entries[OTHERS] = Entry(default.id, [rules.MATCH_ALL], default.target)
        self.current = Plan(self._layout, entries)
        return self.current

    def new_layout(self) -> None:
        """Следующий plan — новая раскладка (sing-box остановлен)."""
        self._layout, self._slots = None, {}
