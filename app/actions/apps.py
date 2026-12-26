"""Приложения групп: перенос между группами, в группу сервера, удаление правила приложения и их отмена."""
from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from types import MappingProxyType

from common import loopback
from common.parser.models import Server
from app.services.ports import Ports
from app.state.models import GROUP, OTHERS, Group, Rule
from app.state.store import Store
from .changes import Changes
from .groups import free_port, server_group


@dataclass(frozen=True)
class MoveChange:
    """Перенос приложений или удаление правила приложения: прежнее состояние для «Вернуть». groups — (место в
    списке групп, копия) групп с auto_port, которые могут опустеть и удалиться, targets — (id правила, action,
    group_id) приложений, removed — (место, правило) удалённых правил; перенос части exe правил — detached:
    (id исходного правила, его прежние exe, id отделённого) каждого; swapped — копия группы, в которой сменился
    сервер (Apps.move_to_server)."""
    groups: tuple[tuple[int, Group], ...]
    targets: tuple[tuple[str, str, str], ...]
    removed: tuple[tuple[int, Rule], ...] = ()
    detached: tuple[tuple[str, tuple[str, ...], str], ...] = ()
    swapped: Group | None = None


class Apps:
    def __init__(self, store: Store, changes: Changes, ports: Ports) -> None:
        self._store = store
        self._changes = changes
        self._ports = ports

    def remove_app(self, rule_id: str) -> MoveChange | None:
        """«Убрать правило» приложения группы: оно идёт через «Все остальные». Опустевшая группа с auto_port
        удаляется; «Вернуть» восстанавливает и её."""
        rules = self._store.rules
        r = rules.get(rule_id)
        g = self._store.groups.get(r.group_id) if r and r.action == GROUP else None
        if not r or r.id == OTHERS or not g:
            return None
        change = replace(self._rules_change([r]), targets=(), removed=((rules.index(r), r),))
        rules.delete({rule_id})
        self._changes.rules()
        return change

    def move_apps(self, rule_ids: Sequence[str], group_id: str,
                  exes: Mapping[str, Sequence[str]] = MappingProxyType({})) -> MoveChange | None:
        """Перенос приложений (правил) в группу: её сервер, порт и включение не меняются, приложения, уже стоящие
        в ней, пропускаются, опустевшие группы с auto_port удаляются. exes — {id правила: его exe}: переносятся
        только они, часть exe правила уходит вместе в одно новое, с теми же условиями и включением
        (RuleList.detach); нет или пусто — правило целиком. Один перенос — одно применение конфига. None —
        переносить нечего."""
        if not self._store.groups.get(group_id):
            return None
        rules, detached = [], []
        for i in rule_ids:
            r = self._store.rules.get(i)
            if not r or (r.action, r.group_id) == (GROUP, group_id):
                continue
            if (wanted := exes.get(i)) and set(r.processes) - set(wanted):
                was = tuple(r.processes)
                if not (r := self._store.rules.detach(i, wanted)):
                    continue  # этих exe в правиле уже нет
                detached.append((i, was, r.id))
            rules.append(r)
        if not rules:
            return None
        change = replace(self._rules_change(rules), detached=tuple(detached))
        for r in rules:
            r.action, r.group_id = GROUP, group_id
        self._changes.rules()
        return change

    def move_others(self, action: str) -> MoveChange | None:
        """«Все остальные» — из группы в DIRECT или BLOCK; опустевшая группа с auto_port удаляется. None — они
        не в группе."""
        others = self._store.rules.others
        if others.action != GROUP:
            return None
        change = self._rules_change([others])
        others.action, others.group_id = action, ""
        self._changes.rules()
        return change

    def move_to_server(self, rule_ids: Sequence[str], server: Server,
                       exes: Mapping[str, Sequence[str]] = MappingProxyType({})) -> MoveChange | None:
        """«Через» → сервер, «Новая группа…»: приложения — в группу только этого сервера (Store.server_group); её
        нет — новая с сервером в свободном слоте, без порта, с auto_port, включённая. Остальные приложения
        прежних групп остаются на месте. exes — как у move_apps. Своя группа приложений (_own_group)
        остаётся и при готовой группе сервера: в ней меняется сервер, имя и порт остаются; None — сервер
        уже её."""
        if own := self._own_group(rule_ids, exes):
            return None if self._store.catalog.ref_of(own, server) else self._swap_server(own, rule_ids, server)
        g = self._store.server_group(server)
        if not g and any(self._store.rules.get(i) for i in rule_ids):
            g = server_group(self._store, server, auto_port=True)
        if not g:
            return None
        return self.move_apps(rule_ids, g.id, exes)

    def _own_group(self, rule_ids: Sequence[str], exes: Mapping[str, Sequence[str]]) -> Group | None:
        """Общая группа правил rule_ids: с auto_port, не заблокирована, один сервер, других приложений нет (и
        exe этих правил, которых нет в exes)."""
        rules = [r for i in rule_ids if (r := self._store.rules.get(i))]
        if not rules or any((wanted := exes.get(r.id)) and set(r.processes) - set(wanted) for r in rules):
            return None
        if {(r.action, r.group_id) for r in rules} != {(GROUP, rules[0].group_id)}:
            return None
        g = self._store.groups.get(rules[0].group_id)
        if not g or not g.auto_port or g.locked or len(g.refs) != 1:
            return None
        others = {r.id for r in self._store.rules.of(g)} - {r.id for r in rules}
        return None if others else g

    def _swap_server(self, g: Group, rule_ids: Sequence[str], server: Server) -> MoveChange:
        """Сервер группы — в том же слоте и рабочий."""
        change = MoveChange((), tuple((i, GROUP, g.id) for i in rule_ids), swapped=copy.deepcopy(g))
        ref = self._store.catalog.ref(server)
        if g.free:
            g.free = ref
        else:
            g.pinned = [ref]
        g.working = server.id
        self._changes.groups()
        return change

    def _rules_change(self, rules: list[Rule]) -> MoveChange:
        """Цели правил и копии групп с auto_port, из которых они уходят: опустевшие удалятся."""
        sources = {r.group_id for r in rules if r.action == GROUP}
        return MoveChange(tuple((i, copy.deepcopy(g)) for i, g in enumerate(self._store.groups)
                                if g.auto_port and g.id in sources),
                          tuple((r.id, r.action, r.group_id) for r in rules))

    def revert(self, change: MoveChange) -> list[tuple[Group, int]]:
        """«Вернуть»: приложения и удалённые правила — на прежние места, сменённый сервер группы — прежний; удалённая
        группа возвращается с прежним портом, если он свободен, иначе с новым. Возвращает (группа, прежний порт) тех,
        чей порт сменился."""
        s = self._store
        if (old := change.swapped) and (g := s.groups.get(old.id)):
            g.pinned, g.free, g.working = copy.deepcopy(old.pinned), copy.deepcopy(old.free), old.working
        for rule_id, was, part_id in change.detached:
            if r := s.rules.get(rule_id):
                r.processes = list(was)
            s.rules.delete({part_id})
        for rule_id, action, group_id in change.targets:
            if r := s.rules.get(rule_id):
                r.action, r.group_id = action, group_id
        for i, rule in change.removed:
            if not s.rules.get(rule.id):
                s.rules.insert(min(i, len(s.rules)), rule)
        s.drop_unused()  # группа, созданная переносом, освобождает порт до возврата прежних
        moved = []
        for i, old in change.groups:
            if not s.groups.get(old.id):
                g = copy.deepcopy(old)
                if g.port and not self._port_reusable(g.port):
                    moved.append((g, g.port))
                    g.port = free_port(s)
                s.groups.insert(min(i, len(s.groups)), g)
        self._changes.rules()
        return moved

    def _port_reusable(self, port: int) -> bool:
        """Порт удалённой группы: не у другой группы и не занят другой программой (ядро может ещё держать его)."""
        return (not any(g.port == port for g in self._store.groups)
                and (loopback.port_free(port) or self._ports.holds(port)))
