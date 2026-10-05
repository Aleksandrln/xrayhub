"""Список правил маршрутизации по приложениям: порядок значим, срабатывает первое совпадение."""
from __future__ import annotations

from dataclasses import replace
from pathlib import PureWindowsPath

from .models import GROUP, Group, Rule


class RuleList(list[Rule]):
    def get(self, rule_id: str) -> Rule | None:
        return next((r for r in self if r.id == rule_id), None)

    def of(self, g: Group) -> list[Rule]:
        """Правила (приложения), которые отправляют трафик в группу."""
        return [r for r in self if r.action == GROUP and r.group_id == g.id]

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

    def move(self, rule_id: str, delta: int) -> bool:
        """Сдвинуть правило на delta позиций в пределах списка. False — ничего не изменилось."""
        r = self.get(rule_id)
        if not r:
            return False
        i = self.index(r)
        j = max(0, min(len(self) - 1, i + delta))
        if i != j:
            self.insert(j, self.pop(i))
        return i != j

    def delete(self, rule_ids: set[str]) -> None:
        self[:] = [r for r in self if r.id not in rule_ids]


def app_name(process: str) -> str:
    """Имя exe в нижнем регистре из имени или пути в списке приложений правила."""
    return PureWindowsPath(process).name.lower()


def _has(rule: Rule, exe: str) -> bool:
    exe = exe.lower()
    return any(app_name(p) == exe for p in rule.processes)
