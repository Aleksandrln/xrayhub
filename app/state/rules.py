"""Список правил маршрутизации по приложениям: порядок значим, срабатывает первое совпадение."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from pathlib import PureWindowsPath

from .models import GROUP, OTHERS, Group, Rule


class RuleList(list[Rule]):
    """others — «Все остальные»: трафик, не попавший под правила. В списке его нет, get и of его находят."""

    def __init__(self, rules: Iterable[Rule] = (), others: Rule | None = None) -> None:
        super().__init__(rules)
        self.others = others or Rule()
        self.others.id = OTHERS

    def get(self, rule_id: str) -> Rule | None:
        return self.others if rule_id == OTHERS else next((r for r in self if r.id == rule_id), None)

    def of(self, g: Group) -> list[Rule]:
        """Правила (приложения), которые отправляют трафик в группу; «Все остальные» — последним."""
        return [r for r in [*self, self.others] if r.action == GROUP and r.group_id == g.id]

    def for_app(self, exe: str) -> Rule | None:
        """Первое правило, под которое подходит приложение exe (имя или путь в списке приложений правила)."""
        return next((r for r in self if _has(r, exe)), None)

    def bound(self, exe: str) -> Rule | None:
        """Правило, которым приложение exe привязано к группе: первое включённое, под которое оно подходит, если
        его действие — группа."""
        r = next((r for r in self if r.enabled and _has(r, exe)), None)
        return r if r and r.action == GROUP else None

    def apps_of(self, group_id: str) -> list[str]:
        """Приложения правил (имена exe в нижнем регистре), привязанные к группе (bound)."""
        names = dict.fromkeys(app_name(p) for r in self for p in r.processes)
        return [n for n in names if (r := self.bound(n)) and r.group_id == group_id]

    def put(self, rule: Rule) -> None:
        """Новое правило — в конец списка, существующее (тот же id) заменяется на месте."""
        i = next((i for i, r in enumerate(self) if r.id == rule.id), None)
        if i is None:
            self.append(rule)
        else:
            self[i] = rule

    def duplicate(self, rule_id: str) -> Rule | None:
        """Копия с новым id сразу после исходного; списки копируются, чтобы правка копии не меняла исходное."""
        r = self.get(rule_id)
        if not r:
            return None
        copy = replace(r, id=Rule().id, processes=list(r.processes), domains=list(r.domains),
                       ip_cidr=list(r.ip_cidr), ports=list(r.ports))
        self.insert(self.index(r) + 1, copy)
        return copy

    def move_past(self, rule_id: str, other_id: str) -> bool:
        """Переставить правило по другую сторону от other: сразу после него, если было выше, иначе сразу перед ним;
        правила между ними не двигаются. False — правила нет или это одно и то же."""
        r, other = self.get(rule_id), self.get(other_id)
        if not r or not other or r is other:
            return False
        after = self.index(r) < self.index(other)
        self.remove(r)
        self.insert(self.index(other) + after, r)
        return True

    def delete(self, rule_ids: set[str]) -> None:
        self[:] = [r for r in self if r.id not in rule_ids]


def app_name(process: str) -> str:
    """Имя exe в нижнем регистре из имени или пути в списке приложений правила."""
    return PureWindowsPath(process).name.lower()


def _has(rule: Rule, exe: str) -> bool:
    exe = exe.lower()
    return any(app_name(p) == exe for p in rule.processes)
