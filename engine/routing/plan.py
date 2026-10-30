"""План маршрутизации по приложениям: правила XrayHub (Route) → слоты раскладки sing-box и хаб xray.

Цель правила — порт группы в xray, DIRECT или BLOCK. Через прокси sing-box шлёт трафик слота socks в хаб xray
(xray.config.hub_fragment) с пользователем слота, хаб через loopback ведёт его в порт группы.

Правила занимают слоты с промежутками: вставка, удаление и перенос правила затрагивают только его слоты.
Не хватило места — новая раскладка (новый gen), sing-box перезапускается с новым конфигом.
"""
from __future__ import annotations

import secrets
from dataclasses import dataclass, field

from common import loopback
from engine.singbox import rules
from engine.singbox.layout import OTHERS, Layout, Slot, slot_user
from engine.xray import config as xray_config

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
    def users(self) -> dict[str, int]:
        """Пользователь хаба → порт xray: слоты, которые идут через прокси."""
        return {slot_user(s): e.target for s, e in self.entries.items() if isinstance(e.target, int)}

    def entry_of(self, chains: list[str]) -> Entry | None:
        """Правило соединения по chains Clash API; None — не правило."""
        return self.entries.get(self.layout.slot_of(chains))

    def route_of(self, meta: dict) -> Entry:
        """Правило, под условия которого подходит соединение (metadata Clash API): первое по порядку слотов."""
        for s in self.layout.keys:
            if (e := self.entries.get(s)) and any(rules.matches(r, meta) for r in e.rules):
                return e
        return self.entries[OTHERS]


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
    """Раскладка и слоты правил между планами; порт и пароль хаба — на сеанс приложения."""

    def __init__(self) -> None:
        self._hub_port = 0
        self._hub_secret = secrets.token_hex(16)
        self._layout: Layout | None = None
        self._slots: dict[str, int] = {}  # id правила → слот в _layout
        self.current: Plan | None = None

    def plan(self, routes: list[Route], default: Route) -> Plan:
        """default — «Все остальные»: его цель и id, условия не учитываются. ids правил уникальны."""
        ids = [r.id for r in routes]
        slots = _assign(ids, self._slots, self._layout.slots) if self._layout else None
        if slots is None:
            self._hub_port = self._hub_port or loopback.free_port()
            self._layout = Layout(_capacity(len(ids)), secrets.token_hex(3), self._hub_port, self._hub_secret)
            slots = _spread(ids)
        self._slots = slots
        entries: dict[Slot, Entry] = {
            slots[r.id]: Entry(r.id, rules.conditions(r.processes, r.domains, r.ip_cidr, r.ports), r.target)
            for r in routes}
        entries[OTHERS] = Entry(default.id, [rules.MATCH_ALL], default.target)
        self.current = Plan(self._layout, entries)
        return self.current

    def new_layout(self, hub_port: bool = False) -> None:
        """Следующий plan — новая раскладка (sing-box остановлен); hub_port — и новый порт хаба (занят)."""
        self._layout, self._slots = None, {}
        if hub_port:
            self._hub_port = 0


def hub(plan: Plan) -> xray_config.Fragment:
    """Хаб xray для plan: пользователи всех слотов раскладки, через прокси — в порт своей группы."""
    lay = plan.layout
    return xray_config.hub_fragment(lay.upstream_port, lay.upstream_secret, [slot_user(s) for s in lay.keys],
                                    plan.users)
