"""Список правил маршрутизации. Два вида: адреса и сети (хосты, IP, порты — без приложений; порядок значим) и приложения
(только exe и папки, у каждого одно правило). Адреса и сети проверяются раньше приложений, затем «Все остальные»."""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from copy import deepcopy
from dataclasses import dataclass, replace
from pathlib import PurePath, PureWindowsPath

from .models import GROUP, OTHERS, Group, Rule, new_id


def is_folder(process: str) -> bool:
    """Папка в списке приложений правила — с разделителем на конце: все программы в ней и вложенных папках."""
    return process.endswith(("\\", "/"))


def pure_path(path: str) -> PurePath:
    return PureWindowsPath(path) if "\\" in path else PurePath(path)


def folder_path(path: str) -> str:
    """Папка для правила: без повторных разделителей (роутер сравнивает начало пути буквально), с одним на конце."""
    p = pure_path(path)
    return str(p).rstrip(p.parser.sep) + p.parser.sep


def is_place(process: str) -> bool:
    """Папка или полный путь не к .exe: файл это или папка, решает роутер по пути программы."""
    path = PureWindowsPath(process)
    return is_folder(process) or path.is_absolute() and path.suffix.lower() != ".exe"


def app_key(process: str) -> str:
    """По чему приложения правил сравниваются, в нижнем регистре: у exe (имя или путь) — имя, у папки (is_place) —
    весь путь: одноимённые папки в разных местах — разные."""
    return (folder_path(process) if is_place(process) else PureWindowsPath(process).name).lower()


def is_site(rule: Rule) -> bool:
    """Правило адресов и сетей: без приложений."""
    return not rule.processes


def _owners(rules: Iterable[Rule]) -> dict[str, Rule]:
    """app_key → первое правило с этим приложением."""
    out: dict[str, Rule] = {}
    for r in rules:
        for p in r.processes:
            out.setdefault(app_key(p), r)
    return out


def _twin(rule: Rule, **changes: object) -> Rule:
    """Копия с новым id и своими списками: правка копии не меняет исходное."""
    return replace(deepcopy(rule), id=new_id(), **changes)


def _in_order(processes: list[str], order: Sequence[str]) -> list[str]:
    """Приложения в прежнем порядке order, добавленные с тех пор — в конце."""
    return [p for p in order if p in processes] + [p for p in processes if p not in order]


@dataclass(frozen=True)
class Claim:
    """Правило rule_id забрало приложения у других (RuleList.put): прежнее состояние для RuleList.give_back. before —
    само правило до этого, None — новое; losers — (место, копия) правил, из которых ушли приложения."""
    rule_id: str
    before: Rule | None
    losers: tuple[tuple[int, Rule], ...]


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
        seen = set(self.owners())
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
        return self.owners().get(exe.lower())

    def owners(self) -> dict[str, Rule]:
        """app_key → правило приложения, как у for_app: для поиска многих сразу."""
        return _owners(self)

    def own(self, exe: str) -> Rule | None:
        """Своё правило приложения exe: правило, под которое оно подходит, если exe в нём один."""
        r = self.for_app(exe)
        return r if r and r.single_app else None

    def bindings(self) -> dict[str, str]:
        """Имя exe или папка (app_key) → id группы, к которой приложение привязано: у первого включённого правила
        с ним действие — группа."""
        on = _owners(r for r in self if r.enabled)
        return {exe: r.group_id for exe, r in on.items() if r.action == GROUP}

    def apps_of(self, group_id: str) -> list[str]:
        """Приложения (app_key), привязанные к группе (bindings)."""
        return [exe for exe, bound in self.bindings().items() if bound == group_id]

    def put(self, rule: Rule) -> Claim | None:
        """Новое правило — в конец своего вида, существующее (тот же id) заменяется на месте. Приложения правила —
        только у него: из других правил они уходят, опустевшие удаляются. None — уходить было неоткуда."""
        taken = {app_key(p) for p in rule.processes}
        losers = tuple((i, deepcopy(r)) for i, r in enumerate(self)
                       if r.id != rule.id and any(app_key(p) in taken for p in r.processes))
        claim = Claim(rule.id, self.get(rule.id), losers) if losers else None
        i = next((i for i, r in enumerate(self) if r.id == rule.id), None)
        if i is None:
            self.insert(len(self.sites) if is_site(rule) else len(self), rule)
        else:
            self[i] = rule
        for _, was in losers:
            r = self.get(was.id)
            r.processes = [p for p in r.processes if app_key(p) not in taken]
            if not r.processes:
                self.delete({r.id})
        self[:] = self.sites + self.apps
        return claim

    def give_back(self, claim: Claim) -> None:
        """Обратно put: забранные приложения — в прежние правила, удалённые правила — на свои места. Правила могли с тех
        пор изменить: возвращается то, что ещё в забравшем правиле. Опустевшее новое удаляется, у изменённого
        возвращается прежний вид."""
        rule = self.get(claim.rule_id)
        if not rule or is_site(rule):
            return
        ours = {app_key(p) for p in rule.processes}
        for i, was in claim.losers:
            r = self.get(was.id)
            back = [p for p in was.processes if app_key(p) in ours]
            if not back or r and is_site(r):
                continue
            if r:
                r.processes = _in_order(r.processes + back, was.processes)
            else:
                self.insert(i, replace(was, processes=back))
            ours -= {app_key(p) for p in back}
        rule.processes = [p for p in rule.processes if app_key(p) in ours]
        if not rule.processes:
            own = [p for p in claim.before.processes if app_key(p) not in self.owners()] if claim.before else []
            if own:
                self[self.index(rule)] = replace(claim.before, processes=own)
            else:
                self.delete({rule.id})
        self[:] = self.sites + self.apps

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
        r.processes = _in_order(r.processes + part.processes, order)
        self.delete({part_id})

    def delete(self, rule_ids: set[str]) -> None:
        self[:] = [r for r in self if r.id not in rule_ids]
