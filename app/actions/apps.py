"""Приложения групп: перенос между группами, в группу сервера, удаление правила приложения и их отмена."""
from __future__ import annotations

import copy
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from common import loopback
from common.parser.models import Server
from app.services.ports import Ports
from app.state.models import GROUP, OTHERS, Group, Rule
from app.state.rules import Claim
from app.state.store import Store
from .changes import Changes
from .groups import free_port, server_group


@dataclass(frozen=True)
class MoveChange:
    """Перенос приложений, удаление или сохранение правила приложения: прежнее состояние для «Вернуть». groups —
    (место в списке групп, копия) групп с auto_port, которые могут опустеть и удалиться, targets — (id правила, action,
    group_id) приложений, removed — (место, правило) удалённых правил; перенос части exe правил — detached:
    (id исходного правила, его прежние exe, id отделённого) каждого; swapped — копия группы, в которой сменился
    сервер (Apps.move_to_server); claim — приложения, которые забрало сохранённое правило (Rules.save)."""
    groups: tuple[tuple[int, Group], ...]
    targets: tuple[tuple[str, str, str], ...]
    removed: tuple[tuple[int, Rule], ...] = ()
    detached: tuple[tuple[str, tuple[str, ...], str], ...] = ()
    swapped: Group | None = None
    claim: Claim | None = None


def left_groups(store: Store, rules: Sequence[Rule]) -> tuple[tuple[int, Group], ...]:
    """(место, копия) групп с auto_port, из которых уходят правила: опустевшие удалятся (MoveChange.groups)."""
    sources = {r.group_id for r in rules if r.action == GROUP}
    return tuple((i, copy.deepcopy(g)) for i, g in enumerate(store.groups) if g.auto_port and g.id in sources)


def _is_part(rule: Rule, exes: Sequence[str]) -> bool:
    """Переносится не всё правило: exes — только часть его приложений; пусто — правило целиком."""
    return bool(exes) and not set(rule.processes) <= set(exes)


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

    def move_apps(self, apps: Mapping[str, Sequence[str]], group_id: str) -> MoveChange | None:
        """Перенос приложений в группу: её сервер, порт и включение не меняются, приложения, уже стоящие в ней,
        пропускаются, опустевшие группы с auto_port удаляются. apps — {id правила: его exe}: переносятся только они,
        часть exe правила уходит вместе в одно новое, с теми же условиями и включением (RuleList.detach); пусто —
        правило целиком. Один перенос — одно применение конфига. None — переносить нечего."""
        if not self._store.groups.get(group_id):
            return None
        rules, detached = [], []
        for r in self._movable(apps):
            if (r.action, r.group_id) == (GROUP, group_id):
                continue
            if _is_part(r, apps[r.id]):
                rule_id, was = r.id, tuple(r.processes)
                r = self._store.rules.detach(rule_id, apps[rule_id])
                detached.append((rule_id, was, r.id))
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

    def move_to_server(self, apps: Mapping[str, Sequence[str]], server: Server) -> MoveChange | None:
        """«Через» → сервер, «Новая группа…»: приложения (apps — как у move_apps) — в группу только этого сервера
        (Store.server_group); её нет — новая с сервером в свободном слоте, без порта, с auto_port, включённая.
        Остальные приложения прежних групп остаются на месте. Своя группа приложений (_own_group) остаётся и при
        готовой группе сервера: в ней меняется сервер, имя и порт остаются. None — сервер уже её или переносить
        нечего."""
        if not (rules := self._movable(apps)):
            return None
        if own := self._own_group(rules, apps):
            return None if self._store.catalog.ref_of(own, server) else self._swap_server(own, rules, server)
        g = self._store.server_group(server) or server_group(self._store, server, auto_port=True)
        return self.move_apps(apps, g.id)

    def _movable(self, apps: Mapping[str, Sequence[str]]) -> list[Rule]:
        """Правила apps, в которых ещё есть что переносить: меню и выбор сервера могли открыть до их правки."""
        return [r for i, exes in apps.items()
                if (r := self._store.rules.get(i)) and (not exes or set(exes) & set(r.processes))]

    def _own_group(self, rules: list[Rule], apps: Mapping[str, Sequence[str]]) -> Group | None:
        """Общая группа правил: с auto_port, не заблокирована, один сервер, других приложений нет, в том числе exe
        этих правил, которые не переносятся."""
        if any(_is_part(r, apps[r.id]) for r in rules):
            return None
        if {(r.action, r.group_id) for r in rules} != {(GROUP, rules[0].group_id)}:
            return None
        g = self._store.groups.get(rules[0].group_id)
        if not g or not g.auto_port or g.locked or len(g.refs) != 1:
            return None
        others = {r.id for r in self._store.rules.of(g)} - {r.id for r in rules}
        return None if others else g

    def _swap_server(self, g: Group, rules: list[Rule], server: Server) -> MoveChange:
        """Сервер группы — в том же слоте и рабочий."""
        change = MoveChange((), tuple((r.id, GROUP, g.id) for r in rules), swapped=copy.deepcopy(g))
        ref = self._store.catalog.ref(server)
        if g.free:
            g.free = ref
        else:
            g.pinned = [ref]
        g.working = server.id
        self._changes.groups()
        return change

    def _rules_change(self, rules: list[Rule]) -> MoveChange:
        """Цели правил и группы, из которых они уходят."""
        return MoveChange(left_groups(self._store, rules), tuple((r.id, r.action, r.group_id) for r in rules))

    def revert(self, change: MoveChange) -> list[tuple[Group, int]]:
        """«Вернуть»: приложения и удалённые правила — на прежние места, правки правил после переноса остаются
        (RuleList.attach, give_back); сменённый сервер группы — прежний; удалённая группа возвращается с прежним
        портом, если он свободен, иначе с новым. Возвращает (группа, прежний порт) тех, чей порт сменился."""
        s = self._store
        if (old := change.swapped) and (g := s.groups.get(old.id)):
            g.pinned, g.free, g.working = copy.deepcopy(old.pinned), copy.deepcopy(old.free), old.working
        if change.claim:
            s.rules.give_back(change.claim)
        for rule_id, was, part_id in change.detached:
            s.rules.attach(rule_id, part_id, was)
        for rule_id, action, group_id in change.targets:
            if r := s.rules.get(rule_id):
                r.action, r.group_id = action, group_id
        for i, rule in change.removed:
            if not s.rules.get(rule.id):
                s.rules.insert(min(i, len(s.rules)), rule)
        s.drop_unused()  # группа, созданная переносом, освобождает порт до возврата прежних
        moved = []
        for i, old in change.groups:
            if not s.groups.get(old.id) and s.rules.of(old):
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
