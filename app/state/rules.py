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
        exe = exe.lower()
        return next((r for r in self if any(PureWindowsPath(p).name.lower() == exe for p in r.processes)), None)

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
