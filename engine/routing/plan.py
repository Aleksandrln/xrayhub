"""План маршрутизации по приложениям: правила XrayHub (Route) → слоты раскладки sing-box и пользователи хаба xray.

Цель правила — порт группы в xray, DIRECT или BLOCK. Через прокси sing-box шлёт трафик слота по VLESS в хаб xray
с пользователем слота, хаб ведёт его по правилам порта группы.

Правила занимают слоты с промежутками: вставка, удаление и перенос правила затрагивают только его слоты.
Не хватило места — новая раскладка (новый gen), sing-box перезапускается с новым конфигом.
"""
from __future__ import annotations

import secrets
from dataclasses import dataclass, field

from engine.singbox import rules
from engine.singbox.layout import OTHERS, Layout, Slot, slot_user

DIRECT, BLOCK = "direct", "block"  # цели правила, кроме порта xray
_MIN_SLOTS = 16
_STEP = 2  # промежуток между правилами новой раскладки: место для вставки


@dataclass
class Route:
    """Правило XrayHub для sing-box. target — локальный порт xray, DIRECT или BLOCK.
    Условия — AND, значения внутри списка — OR; пустой список условием не считается."""
    target: int | str
    processes: list[str] = field(default_factory=list)  # имена exe или полные пути
    domains: list[str] = field(default_factory=list)    # суффиксы
    ip_cidr: list[str] = field(default_factory=list)
    ports: list[int | str] = field(default_factory=list)  # 443, "8000-9000"
    id: str = ""  # id правила XrayHub


@dataclass(frozen=True)
class Entry:
    """Правило в слоте: условия (headless rules sing-box) и цель."""
    rule_id: str
    rules: list[dict]
    target: int | str


@dataclass(frozen=True)
class Plan:
    layout: Layout
    entries: dict[Slot, Entry]  # OTHERS — всегда

    @property
    def app_rules(self) -> dict[str, int]:
        """Правила приложений через прокси: пользователь слота в хабе xray → порт группы. У слота без порта
        пользователя нет: хаб его отклоняет (блокировка)."""
        return {slot_user(s): e.target for s, e in self.entries.items() if isinstance(e.target, int)}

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
