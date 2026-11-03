"""Правила маршрутизации по приложениям."""
from __future__ import annotations

from common.texts import T
from engine.singbox import rules as sb_rules
from app.state.models import GROUP, Rule
from app.state.rules import app_name
from app.state.store import Store
from .changes import Changes


class Rules:
    def __init__(self, store: Store, changes: Changes) -> None:
        self._store = store
        self._changes = changes

    def check(self, rule: Rule) -> str:
        """'' или текст ошибки."""
        try:
            sb_rules.port_items(rule.ports)
            sb_rules.check_cidr(rule.ip_cidr)
        except ValueError as e:
            return str(e)
        if rule.action == GROUP and not self._store.groups.get(rule.group_id):
            return T.rules.no_group
        return ""

    def save(self, rule: Rule) -> None:
        self._store.rules.put(rule)
        self._changes.rules()

    def duplicate(self, rule_id: str) -> Rule | None:
        if copy := self._store.rules.duplicate(rule_id):
            self._changes.rules()
        return copy

    def remove(self, rule_id: str) -> None:
        self._store.rules.delete({rule_id})
        self._changes.rules()

    def move_past(self, rule_id: str, other_id: str) -> None:
        """«Выше» и «Ниже»: other — соседнее показанное правило (RuleList.move_past)."""
        if self._store.rules.move_past(rule_id, other_id):
            self._changes.rules()

    def merge(self, rule_id: str, other_ids: set[str]) -> None:
        """«Сгруппировать с»: приложения правил other_ids — в одно правило (RuleList.merge)."""
        if self._store.rules.merge(rule_id, other_ids):
            self._changes.rules()

    def split(self, rule_id: str) -> None:
        """«Разгруппировать»: по правилу на приложение (RuleList.split)."""
        if self._store.rules.split(rule_id):
            self._changes.rules()

    def set_enabled(self, rule_id: str, on: bool) -> None:
        if r := self._store.rules.get(rule_id):
            r.enabled = on
            self._changes.rules()

    def route_to_group(self, rule_id: str, group_id: str) -> None:
        if (r := self._store.rules.get(rule_id)) and self._store.groups.get(group_id):
            r.action, r.group_id = GROUP, group_id
            self._changes.rules()

    def set_on_port_down(self, action: str) -> None:
        """DIRECT или BLOCK вместо группы любого правила, если она не работает (Settings.on_port_down)."""
        self._store.settings.on_port_down = action
        self._changes.rules()

    def route_direct(self, rule_id: str, action: str) -> None:
        """DIRECT или BLOCK."""
        if r := self._store.rules.get(rule_id):
            r.action, r.group_id = action, ""
            self._changes.rules()

    def add_before(self, rule: Rule, other_id: str) -> None:
        """Новое правило перед other_id — проверяется раньше него («Правило для хоста» в «Соединениях»);
        other_id нет в списке («Все остальные») — в конец."""
        rules = self._store.rules
        other = rules.get(other_id)
        rules.insert(rules.index(other) if other in rules else len(rules), rule)
        self._changes.rules()

    def app_rule(self, exe: str, path: str = "") -> Rule:
        """Своё правило приложения (один exe, без других условий), включённое. Нет — новое «Напрямую»: перед первым
        правилом, под которое exe подходит, иначе в конец. Изменение сообщает следующая команда (цель правила).
        path — путь exe для известных приложений."""
        rules = self._store.rules
        rule = rules.own(exe)
        if not rule:
            old = rules.for_app(exe)
            rule = Rule(processes=[exe])
            rules.insert(rules.index(old) if old else len(rules), rule)
        rule.enabled = True
        if path:
            self._store.remember_apps(path)
        return rule

    def add_app(self, group_id: str, exe: str, path: str = "") -> Rule | None:
        """Привязка exe к группе («+ Приложение», «Добавить приложения») — его правилом (app_rule). Возвращает
        правило приложения."""
        if not self._store.groups.get(group_id):
            return None
        rule = self.app_rule(exe, path)
        rule.action, rule.group_id = GROUP, group_id
        self._changes.rules()
        return rule

    def unbind_app(self, exe: str) -> None:
        """exe больше не привязан к группе: своё правило удаляется, из общего exe убирается; правило с одним exe
        и другими условиями выключается — условия остаются в «Правилах»."""
        if not (r := self._store.rules.bound(exe)):
            return
        rest = [p for p in r.processes if app_name(p) != exe.lower()]
        if rest:
            r.processes = rest
        elif r.domains or r.ip_cidr or r.ports:
            r.enabled = False
        else:
            self._store.rules.delete({r.id})
        self._changes.rules()
