"""Автогруппы: сервер на приложения, перенос приложений между группами и его отмена."""
from __future__ import annotations

import copy
from dataclasses import dataclass, replace

from common import loopback
from common.parser.models import Server
from app.services.ports import Ports
from app.state.models import AUTO_GROUP, GROUP, OTHERS, Group, Rule
from app.state.store import Store
from .changes import Changes
from .groups import free_port, promote


@dataclass(frozen=True)
class AutoChange:
    """Смена сервера автогруппы, перенос приложений или удаление правила приложения: прежнее состояние для
    «Вернуть». groups — (место в списке групп, копия) затронутых автогрупп, targets — (id правила, action,
    group_id) приложений, removed — (место, правило) удалённых правил."""
    groups: tuple[tuple[int, Group], ...]
    targets: tuple[tuple[str, str, str], ...]
    removed: tuple[tuple[int, Rule], ...] = ()


class Autos:
    def __init__(self, store: Store, changes: Changes, ports: Ports) -> None:
        self._store = store
        self._changes = changes
        self._ports = ports

    def make_group(self, group_id: str) -> None:
        """«Сделать группой»: автогруппа становится обычной и выбранной, порт и приложения остаются."""
        if (g := self._store.groups.get(group_id)) and g.auto:
            promote(self._store, g)
            self._store.selected = g.id
            self._changes.groups()

    def demote(self, group_id: str, port: int) -> None:
        """Отмена make_group и set_port автогруппы: снова автогруппа с прежним портом."""
        g = self._store.groups.get(group_id)
        if not g or g.auto or len(g.pinned) != 1 or g.free:
            return
        srv = self._store.catalog.find(g.pinned[0])
        g.kind, g.name = AUTO_GROUP, srv.name if srv else g.pinned[0].name
        g.port, g.locked = port, False
        self._absorb_twins(g)
        self._changes.post_event("rules")
        self._changes.groups()

    def _absorb_twins(self, g: Group) -> None:
        """Приложения других автогрупп сервера g переходят в g, те удаляются: на сервер — одна автогруппа."""
        if not (srv := self._store.catalog.find(g.pinned[0])):
            return
        for twin in self._store.auto_groups_of(srv):
            if twin is not g:
                for r in self._store.rules.of(twin):
                    r.group_id = g.id
                self._store.remove_group(twin.id)

    def set_server(self, group_id: str, server: Server) -> AutoChange | None:
        """Сервер автогруппы для всех её приложений; порт и включение остаются. У нового сервера уже есть
        автогруппа — приложения переходят в неё, эта удаляется, её порт освобождается. None — сервер тот же."""
        g = self._store.groups.get(group_id)
        cur = self._store.catalog.resolve(g) if g and g.auto else None
        if not g or not g.auto or cur and (cur.source, cur.id) == (server.source, server.id):
            return None
        change = self._auto_change(g)
        if twin := self._store.auto_group(server):
            for r in self._store.rules.of(g):
                r.group_id = twin.id
            self._store.remove_group(g.id)
        else:
            g.pinned, g.working, g.name = [self._store.catalog.ref(server)], server.id, server.name
        self._changes.rules()
        return change

    def remove_app(self, rule_id: str) -> AutoChange | None:
        """«Убрать правило» приложения группы: оно идёт через «Все остальные». Последнее приложение автогруппы
        ушло — она удаляется; «Вернуть» восстанавливает и её."""
        rules = self._store.rules
        r = rules.get(rule_id)
        g = self._store.groups.get(r.group_id) if r and r.action == GROUP else None
        if not r or r.id == OTHERS or not g:
            return None
        change = replace(self._auto_change(g) if g.auto else AutoChange((), ()), removed=((rules.index(r), r),))
        rules.delete({rule_id})
        self._changes.rules()
        return change

    def move_apps(self, rule_ids: list[str], group_id: str) -> AutoChange | None:
        """Перенос приложений (правил) в группу или автогруппу: её сервер, порт и включение не меняются,
        приложения, уже стоящие в ней, пропускаются, опустевшие автогруппы удаляются. Один перенос — одно
        применение конфига. None — переносить нечего."""
        rules = [r for i in rule_ids
                 if (r := self._store.rules.get(i)) and (r.action, r.group_id) != (GROUP, group_id)]
        if not self._store.groups.get(group_id) or not rules:
            return None
        change = self._rules_change(rules)
        for r in rules:
            r.action, r.group_id = GROUP, group_id
        self._changes.rules()
        return change

    def move_to_server(self, rule_ids: list[str], server: Server) -> AutoChange | None:
        """«Другой сервер…»: приложения — в автогруппу сервера; её нет — создаётся со свободным портом
        и включается. Остальные приложения прежних групп остаются на месте."""
        g = self._store.auto_group(server)
        if not g and any(self._store.rules.get(i) for i in rule_ids):
            g = Group(server.name, [self._store.catalog.ref(server)], working=server.id,
                      port=free_port(self._store), enabled=True, kind=AUTO_GROUP)
            self._store.groups.append(g)
        return self.move_apps(rule_ids, g.id) if g else None

    def _auto_change(self, g: Group) -> AutoChange:
        return AutoChange(((self._store.groups.index(g), copy.deepcopy(g)),),
                          tuple((r.id, r.action, r.group_id) for r in self._store.rules.of(g)))

    def _rules_change(self, rules: list[Rule]) -> AutoChange:
        """Цели правил и копии автогрупп, из которых они уходят: опустевшие удалятся."""
        sources = {r.group_id for r in rules if r.action == GROUP}
        return AutoChange(tuple((i, copy.deepcopy(g)) for i, g in enumerate(self._store.groups)
                                if g.auto and g.id in sources),
                          tuple((r.id, r.action, r.group_id) for r in rules))

    def revert(self, change: AutoChange) -> list[tuple[Group, int]]:
        """«Вернуть»: приложения и удалённые правила — на прежние места, у автогрупп — прежний сервер; удалённая
        автогруппа возвращается с прежним портом, если он свободен, иначе с новым. Возвращает (автогруппа,
        прежний порт) тех, чей порт сменился."""
        s = self._store
        if any((g := s.groups.get(old.id)) and not g.auto for _, old in change.groups):
            return []
        for rule_id, action, group_id in change.targets:
            if r := s.rules.get(rule_id):
                r.action, r.group_id = action, group_id
        for i, rule in change.removed:
            if not s.rules.get(rule.id):
                s.rules.insert(min(i, len(s.rules)), rule)
        s.drop_empty_autos()  # автогруппа, созданная переносом, освобождает порт до возврата прежних
        restored, moved = [], []
        for i, old in change.groups:
            if g := s.groups.get(old.id):
                g.pinned, g.working, g.name = copy.deepcopy(old.pinned), old.working, old.name
            else:
                g = copy.deepcopy(old)
                if not self._port_reusable(g.port):
                    moved.append((g, g.port))
                    g.port = free_port(s)
                s.groups.insert(min(i, len(s.groups)), g)
            restored.append(g)
        for g in restored:
            if s.groups.get(g.id):
                self._absorb_twins(g)
        self._changes.rules()
        return moved

    def _port_reusable(self, port: int) -> bool:
        """Порт удалённой группы: не у другой группы и не занят другой программой (ядро может ещё держать его)."""
        return (not any(g.port == port for g in self._store.groups)
                and (loopback.port_free(port) or self._ports.up(port)))
