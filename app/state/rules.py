"""Список правил маршрутизации. Два вида: адреса и сети (хосты, IP, порты — без приложений; порядок значим) и приложения
(только exe и папки, у каждого одно правило). Адреса и сети проверяются раньше приложений, затем «Все остальные»."""
from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from copy import deepcopy
from dataclasses import replace
from pathlib import PurePath, PureWindowsPath

from .models import GROUP, OTHERS, Group, Rule, new_id

_VERSIONED = re.compile(r"(app-|v)?\d+(\.\d+)+([-+_.][\da-z.]+)?", re.IGNORECASE)  # «app-1.0.9175», «v2.1-beta»
# Общие папки программ: из папки с версией в них правило не поднимается.
_SHARED = {"program files", "program files (x86)", "programdata", "programs", "local", "roaming"}


def is_folder(process: str) -> bool:
    """Папка в списке приложений правила — с разделителем на конце: все программы в ней и вложенных папках."""
    return process.endswith(("\\", "/"))


def _pure(path: str) -> PurePath:
    return PureWindowsPath(path) if "\\" in path else PurePath(path)


def folder_path(path: str) -> str:
    """Папка для правила: без повторных разделителей (роутер сравнивает начало пути буквально), с одним на конце."""
    p = _pure(path)
    return str(p).rstrip(p.parser.sep) + p.parser.sep


def is_full_path(path: str) -> bool:
    return _pure(path).is_absolute()


def program_folder(path: str) -> str:
    """Папка для правила по пути программы. Папка с версией в имени после обновления будет другой, поэтому берётся
    та, где она лежит, если это не диск и не общая папка программ. "" — путь неполный или приложение Microsoft Store:
    у него версия в имени самой папки, а выше — все приложения Store."""
    if not is_full_path(path):
        return ""
    folder = _pure(path).parent
    if any(p.lower() == "windowsapps" for p in folder.parts):
        return ""
    for outer in reversed([folder, *folder.parents]):
        above = outer.parent
        if _VERSIONED.fullmatch(outer.name) and above.name and above.name.lower() not in _SHARED:
            folder = above
            break
    return folder_path(str(folder))


def app_key(process: str) -> str:
    """По чему приложения правил сравниваются, в нижнем регистре: у exe (имя или путь) — имя, у папки — весь путь:
    одноимённые папки в разных местах — разные."""
    return (folder_path(process) if is_folder(process) else PureWindowsPath(process).name).lower()


def is_site(rule: Rule) -> bool:
    """Правило адресов и сетей: без приложений."""
    return not rule.processes


def _has(rule: Rule, exe: str) -> bool:
    exe = exe.lower()
    return any(app_key(p) == exe for p in rule.processes)


def _twin(rule: Rule, **changes: object) -> Rule:
    """Копия с новым id и своими списками: правка копии не меняет исходное."""
    return replace(deepcopy(rule), id=new_id(), **changes)


class RuleList(list[Rule]):
    """Порядок списка — порядок проверки: сначала адреса и сети, затем приложения. others — «Все
    остальные»: трафик, не попавший под правила, всегда включено. В списке его нет, get и of его находят."""

    def __init__(self, rules: Iterable[Rule] = (), others: Rule | None = None) -> None:
        super().__init__(rules)
        self.others = others or Rule()
        self.others.id = OTHERS
        self.others.enabled = True

    @property
    def sites(self) -> list[Rule]:
        return [r for r in self if is_site(r)]

    @property
    def apps(self) -> list[Rule]:
        return [r for r in self if not is_site(r)]

    def add(self, rules: Iterable[Rule]) -> None:
        """Правила — в конец своего вида; exe, у которого уже есть правило, остаётся в нём, опустевшие правила
        не добавляются."""
        seen = {app_key(p) for r in self.apps for p in r.processes}
        for r in rules:
            if not is_site(r):
                r.processes = [p for p in r.processes if app_key(p) not in seen]
                seen |= {app_key(p) for p in r.processes}
                if not r.processes:
                    continue
            self.append(r)
        self[:] = self.sites + self.apps

    def get(self, rule_id: str) -> Rule | None:
        return self.others if rule_id == OTHERS else next((r for r in self if r.id == rule_id), None)

    def of(self, g: Group) -> list[Rule]:
        """Правила (приложения), которые отправляют трафик в группу; «Все остальные» — последним."""
        return [r for r in [*self, self.others] if r.action == GROUP and r.group_id == g.id]

    def apps_in(self, g: Group) -> list[Rule]:
        """Правила приложений группы и «Все остальные» через неё — чипы карточки группы."""
        return [r for r in self.of(g) if r.processes or r is self.others]

    def for_app(self, exe: str) -> Rule | None:
        """Первое правило, в списке приложений которого есть exe (имя) или папка (ключ — app_key). Программу внутри
        папки по правилу папки не находит."""
        return next((r for r in self if _has(r, exe)), None)

    def own(self, exe: str) -> Rule | None:
        """Своё правило приложения exe: правило, под которое оно подходит, если exe в нём один."""
        r = self.for_app(exe)
        return r if r and r.single_app else None

    def bindings(self) -> dict[str, str]:
        """Имя exe или папка (app_key) → id группы, к которой приложение привязано: у первого включённого правила
        с ним действие — группа."""
        first: dict[str, Rule] = {}
        for r in self:
            if r.enabled:
                for p in r.processes:
                    first.setdefault(app_key(p), r)
        return {exe: r.group_id for exe, r in first.items() if r.action == GROUP}

    def apps_of(self, group_id: str) -> list[str]:
        """Приложения (app_key), привязанные к группе (bindings)."""
        return [exe for exe, bound in self.bindings().items() if bound == group_id]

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
        exes = {app_key(p) for p in rule.processes}
        emptied = set()
        for r in self.apps:
            if r is not rule:
                r.processes = [p for p in r.processes if app_key(p) not in exes]
                if not r.processes:
                    emptied.add(r.id)
        self.delete(emptied)

    def duplicate(self, rule_id: str) -> Rule | None:
        """Копия с новым id сразу после исходного."""
        r = self.get(rule_id)
        if not r:
            return None
        twin = _twin(r)
        self.insert(self.index(r) + 1, twin)
        return twin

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
        """Правила приложений, которые можно объединить с этим: цель, включённость, children и obey те же."""
        r = self.get(rule_id)
        if r not in self or is_site(r):
            return []

        def key(x: Rule) -> tuple:
            return x.action, x.group_id, x.enabled, x.children, x.obey

        return [x for x in self.apps if x is not r and key(x) == key(r)]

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
        parts = [_twin(r, name="", processes=[p]) for p in r.processes]
        parts[0].id = r.id
        i = self.index(r)
        self[i:i + 1] = parts
        return parts

    def detach(self, rule_id: str, processes: Iterable[str]) -> Rule | None:
        """Часть приложений правила — в своё правило сразу перед исходным (порядок проверки тот же), прочие поля
        копируются, имя — нет; None — правила или приложений в нём нет, или это все его приложения."""
        r = self.get(rule_id)
        taken = set(processes)
        moved = [p for p in r.processes if p in taken] if r in self else []
        if not moved or len(moved) == len(r.processes):
            return None
        part = _twin(r, name="", processes=moved)
        r.processes = [p for p in r.processes if p not in taken]
        self.insert(self.index(r), part)
        return part

    def attach(self, rule_id: str, part_id: str, order: Sequence[str]) -> None:
        """Обратно detach: приложения отделённого правила — в исходное, order — прежний порядок. Правила могли с тех
        пор изменить: возвращается то, что осталось в отделённом, добавленное в исходное — в конце. Исходного нет или
        оно теперь адресов и сетей — отделённое остаётся своим правилом."""
        r, part = self.get(rule_id), self.get(part_id)
        if not r or is_site(r) or not part:
            return
        now = r.processes + part.processes
        r.processes = [p for p in order if p in now] + [p for p in now if p not in order]
        self.delete({part_id})

    def delete(self, rule_ids: set[str]) -> None:
        self[:] = [r for r in self if r.id not in rule_ids]
