"""Список правил маршрутизации по приложениям: порядок значим, срабатывает первое совпадение."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from pathlib import PureWindowsPath

from .models import GROUP, OTHERS, Group, Rule


def app_name(process: str) -> str:
    """Имя exe в нижнем регистре из имени или пути в списке приложений правила."""
    return PureWindowsPath(process).name.lower()


def _same_but_apps(a: Rule, b: Rule) -> bool:
    """У обоих правил есть приложения, остальное, кроме имени, совпадает."""
    same = (a.action, a.group_id, a.enabled) == (b.action, b.group_id, b.enabled)
    return bool(same and a.processes and b.processes) and all(
        {str(x).lower() for x in getattr(a, f)} == {str(x).lower() for x in getattr(b, f)}
        for f in ("domains", "ip_cidr", "ports"))


def _has(rule: Rule, exe: str) -> bool:
    exe = exe.lower()
    return any(app_name(p) == exe for p in rule.processes)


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

    def own(self, exe: str) -> Rule | None:
        """Своё правило приложения exe: первое, под которое оно подходит, если в нём один exe и других условий
        нет."""
        r = self.for_app(exe)
        return r if r and r.single_app else None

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

    def mergeable(self, rule_id: str) -> list[Rule]:
        """Правила, которые можно объединить с этим: приложения есть у обоих, цель, включённость и прочие условия
        одинаковы — объединение меняет только порядок проверки."""
        r = self.get(rule_id)
        return [x for x in self if x is not r and _same_but_apps(r, x)] if r in self else []

    def merge(self, rule_id: str, other_ids: set[str]) -> bool:
        """Приложения правил other_ids (из mergeable) — в это правило; оно встаёт на место верхнего из них,
        остальные удаляются. False — объединять нечего."""
        r = self.get(rule_id)
        others = [x for x in self.mergeable(rule_id) if x.id in other_ids]
        if not others:
            return False
        at = min(self.index(x) for x in [r, *others])
        for x in others:
            have = {p.lower() for p in r.processes}
            r.processes += [p for p in x.processes if p.lower() not in have]
        self.delete({x.id for x in others} | {r.id})
        self.insert(at, r)
        return True

    def split(self, rule_id: str) -> list[Rule]:
        """Правило с несколькими приложениями — правила по одному на месте исходного (первое — с его id, имя
        не переносится), прочие поля копируются; [] — правила нет или приложение одно."""
        r = self.get(rule_id)
        if r not in self or len(r.processes) < 2:
            return []
        parts = [replace(r, id=r.id if i == 0 else Rule().id, name="", processes=[p], domains=list(r.domains),
                         ip_cidr=list(r.ip_cidr), ports=list(r.ports)) for i, p in enumerate(r.processes)]
        i = self.index(r)
        self[i:i + 1] = parts
        return parts

    def detach(self, rule_id: str, process: str) -> Rule | None:
        """Приложение правила нескольких — в своё правило сразу перед исходным (порядок проверки тот же), прочие
        поля копируются, имя — нет; None — правила или приложения нет, или оно одно."""
        r = self.get(rule_id)
        if r not in self or len(r.processes) < 2 or process not in r.processes:
            return None
        part = replace(r, id=Rule().id, name="", processes=[process], domains=list(r.domains),
                       ip_cidr=list(r.ip_cidr), ports=list(r.ports))
        r.processes = [p for p in r.processes if p != process]
        self.insert(self.index(r), part)
        return part

    def delete(self, rule_ids: set[str]) -> None:
        self[:] = [r for r in self if r.id not in rule_ids]
