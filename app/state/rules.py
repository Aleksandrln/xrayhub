"""Список правил маршрутизации. Два вида: сайты и сети (хосты, IP, порты — без приложений; порядок значим) и приложения
(только exe, у каждого exe одно правило). Сайты и сети проверяются раньше приложений, затем «Все остальные»."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from pathlib import PureWindowsPath

from .models import GROUP, OTHERS, Group, Rule


def app_name(process: str) -> str:
    """Имя exe в нижнем регистре из имени или пути в списке приложений правила."""
    return PureWindowsPath(process).name.lower()


def is_site(rule: Rule) -> bool:
    """Правило сайтов и сетей: без приложений."""
    return not rule.processes


def _has(rule: Rule, exe: str) -> bool:
    exe = exe.lower()
    return any(app_name(p) == exe for p in rule.processes)


class RuleList(list[Rule]):
    """Порядок списка — порядок проверки: сначала сайты и сети, затем приложения (normalize). others — «Все
    остальные»: трафик, не попавший под правила. В списке его нет, get и of его находят."""

    def __init__(self, rules: Iterable[Rule] = (), others: Rule | None = None) -> None:
        super().__init__(rules)
        self.others = others or Rule()
        self.others.id = OTHERS

    @property
    def sites(self) -> list[Rule]:
        return [r for r in self if is_site(r)]

    @property
    def apps(self) -> list[Rule]:
        return [r for r in self if not is_site(r)]

    def normalize(self) -> list[tuple[Rule, str]]:
        """Сайты и сети — перед приложениями; exe, у которого несколько правил, остаётся в первом (оно и срабатывало),
        опустевшие правила удаляются. Правило «приложения + хосты, IP или порты» (прежний формат) становится
        выключенным правилом сайтов и сетей: включённым оно действовало бы на все приложения. Возвращает такие
        правила и их прежние приложения через запятую (Changes.report_mixed)."""
        mixed = [(r, ", ".join(dict.fromkeys(app_name(p) for p in r.processes)))
                 for r in self if r.processes and (r.domains or r.ip_cidr or r.ports)]
        for r, _ in mixed:
            r.processes, r.enabled = [], False
        sites, apps, seen = self.sites, [], set()
        for r in self.apps:
            r.processes = [p for p in r.processes if app_name(p) not in seen]
            seen |= {app_name(p) for p in r.processes}
            if r.processes:
                apps.append(r)
        self[:] = sites + apps
        return mixed

    def get(self, rule_id: str) -> Rule | None:
        return self.others if rule_id == OTHERS else next((r for r in self if r.id == rule_id), None)

    def of(self, g: Group) -> list[Rule]:
        """Правила (приложения), которые отправляют трафик в группу; «Все остальные» — последним."""
        return [r for r in [*self, self.others] if r.action == GROUP and r.group_id == g.id]

    def apps_in(self, g: Group) -> list[Rule]:
        """Правила приложений группы и «Все остальные» через неё — чипы карточки группы."""
        return [r for r in self.of(g) if r.processes or r is self.others]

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
        """Новое правило — в конец своего вида, существующее (тот же id) заменяется на месте. Exe правила
        приложений уходят из других правил (опустевшие удаляются)."""
        i = next((i for i, r in enumerate(self) if r.id == rule.id), None)
        if i is None:
            self.insert(len(self.sites) if is_site(rule) else len(self), rule)
        else:
            self[i] = rule
        if not is_site(rule):
            self._claim(rule)
        self[:] = self.sites + self.apps

    def _claim(self, rule: Rule) -> None:
        """Exe правила приложений — только у него: из других правил убираются, опустевшие удаляются."""
        exes = {app_name(p) for p in rule.processes}
        emptied = []
        for r in self.apps:
            if r is not rule:
                r.processes = [p for p in r.processes if app_name(p) not in exes]
                if not r.processes:
                    emptied.append(r)
        self[:] = [r for r in self if all(r is not e for e in emptied)]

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
        правила между ними не двигаются. False — правила нет, это одно и то же или они разного вида."""
        r, other = self.get(rule_id), self.get(other_id)
        if not r or not other or r is other or is_site(r) != is_site(other):
            return False
        after = self.index(r) < self.index(other)
        self.remove(r)
        self.insert(self.index(other) + after, r)
        return True

    def mergeable(self, rule_id: str) -> list[Rule]:
        """Правила приложений, которые можно объединить с этим: цель и включённость те же."""
        r = self.get(rule_id)
        if r not in self or is_site(r):
            return []
        key = (r.action, r.group_id, r.enabled)
        return [x for x in self.apps if x is not r and (x.action, x.group_id, x.enabled) == key]

    def merge(self, rule_id: str, other_ids: set[str]) -> bool:
        """Приложения правил other_ids (из mergeable) — в это правило; оно встаёт на место верхнего из них,
        остальные удаляются. False — объединять нечего."""
        r = self.get(rule_id)
        others = [x for x in self.mergeable(rule_id) if x.id in other_ids]
        if not others:
            return False
        at = min(self.index(x) for x in [r, *others])
        for x in others:
            r.processes += x.processes
        self.delete({x.id for x in others} | {r.id})
        self.insert(at, r)
        return True

    def split(self, rule_id: str) -> list[Rule]:
        """Правило нескольких приложений — правила по одному на месте исходного (первое — с его id, имя
        не переносится), цель и включённость копируются; [] — правила нет или приложение одно."""
        r = self.get(rule_id)
        if r not in self or len(r.processes) < 2:
            return []
        parts = [replace(r, id=r.id if i == 0 else Rule().id, name="", processes=[p])
                 for i, p in enumerate(r.processes)]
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
