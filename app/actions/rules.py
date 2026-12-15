"""Правила маршрутизации: адреса и сети, приложения (app.state.rules)."""
from __future__ import annotations

from common.texts import T
from engine.singbox import rules as sb_rules
from app.state.models import GROUP, OTHERS, Rule
from app.state.store import Store
from .changes import Changes
from .groups import Groups


class Rules:
    def __init__(self, store: Store, changes: Changes, groups: Groups) -> None:
        self._store = store
        self._changes = changes
        self._groups = groups

    def check(self, rule: Rule) -> str:
        """'' или текст ошибки. Правило без условий ловит весь трафик — это только «Все остальные». Приложения
        с хостами, IP или портами в одном правиле не сочетаются. Правило адресов и сетей — хотя бы на TUN или порты."""
        try:
            sb_rules.port_items(rule.ports)
            sb_rules.check_cidr(rule.ip_cidr)
        except ValueError as e:
            return str(e)
        if rule.action == GROUP and not self._store.groups.get(rule.group_id):
            return T.rules.no_group
        if rule.id != OTHERS and not (rule.processes or rule.domains or rule.ip_cidr or rule.ports):
            return T.rules.no_conditions
        if rule.processes and (rule.domains or rule.ip_cidr or rule.ports):
            return T.rules.mixed
        if rule.id != OTHERS and not rule.processes and not (rule.via_tun or rule.via_ports):
            return T.rules.no_via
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
        """Включение правила включает его выключенную группу; выключение последнего включённого правила группы
        выключает её."""
        if not (r := self._store.rules.get(rule_id)):
            return
        r.enabled = on
        g = self._store.groups.get(r.group_id) if r.action == GROUP else None
        if g and on and not g.enabled:
            self._groups.power(g, True)
        elif g and not on and g.enabled and not any(x.enabled for x in self._store.rules.of(g)):
            g.enabled = False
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

    def add_site_first(self, rule: Rule) -> None:
        """Правило адресов и сетей — первым в списке, проверяется раньше остальных («Правило для хоста»
        в «Соединениях»)."""
        self._store.rules.insert(0, rule)
        self._changes.rules()

    def app_rule(self, exe: str, path: str = "") -> Rule:
        """Своё правило приложения (один exe), включённое. Нет — новое «Напрямую», exe уходит из прежнего правила
        (RuleList.put). Изменение сообщает следующая команда (цель правила). path — путь exe для известных
        приложений."""
        rules = self._store.rules
        rule = rules.own(exe)
        if not rule:
            rule = Rule(processes=[exe])
            rules.put(rule)
        rule.enabled = True
        if path:
            self._store.remember_apps(path)
        return rule

    def add_apps(self, rule: Rule) -> None:
        """Новое правило приложений («+» группы): его exe уходят из других правил (RuleList.put)."""
        self._store.rules.put(rule)
        self._changes.rules()
