"""Дочерние процессы приложений правил. sing-box сравнивает только имя или путь exe соединения, о родителе не знает:
потомок без своего правила попадает в правило предка именем своего exe в условиях (Route.processes)."""
from __future__ import annotations

import re
import threading
from collections.abc import Callable
from dataclasses import dataclass

from common import processes
from common.processes import Node
from engine.singbox import rules

_EVERY = 0.2  # с: опрос дерева процессов (в Windows — один системный вызов)

type _Key = tuple[int, float]  # процесс: pid и время запуска


@dataclass(frozen=True)
class Spec:
    """Включённое правило приложений; список — в порядке проверки."""
    rule_id: str
    processes: tuple[str, ...]
    children: bool


def _ancestor(pid: int, tree: dict[int, Node], owners: dict[int, Spec | None]) -> int:
    """Ближайший предок со своим правилом; 0 — нет. Родитель, запущенный позже потомка, — чужой процесс
    с освободившимся PID: цепочка на нём обрывается."""
    seen, node = {pid}, tree[pid]
    while (ppid := node.ppid) in tree and ppid not in seen:
        parent = tree[ppid]
        if parent.started > node.started:
            return 0
        if owners[ppid]:
            return ppid
        seen.add(ppid)
        node = parent
    return 0


def _inherit(specs: list[Spec], tree: dict[int, Node]) -> dict[tuple[str, str], set[_Key]]:
    """Потомки без своего правила: (id правила, имя exe в нижнем регистре) → предки с этим правилом. Правило процесса —
    первое, под которое подходит путь exe (как в sing-box; пути нет — имя, правило с путём тогда не подходит). Решает
    ближайший предок с правилом: без children у его правила потомки не наследуют."""
    compiled = [(s, [re.compile(p) for p in rules.process_rule(list(s.processes))["process_path_regex"]])
                for s in specs]
    by_exe: dict[str, Spec | None] = {}  # путь (имя) → правило: копий одного exe много

    def owner(n: Node) -> Spec | None:
        exe = n.path or n.name
        if exe not in by_exe:
            by_exe[exe] = next((s for s, pats in compiled if exe and any(p.search(exe) for p in pats)), None)
        return by_exe[exe]

    owners = {pid: owner(n) for pid, n in tree.items()}
    out: dict[tuple[str, str], set[_Key]] = {}
    for pid, n in tree.items():
        if n.name and not owners[pid] and (anc := _ancestor(pid, tree, owners)) and (spec := owners[anc]).children:
            out.setdefault((spec.rule_id, n.name.lower()), set()).add((anc, tree[anc].started))
    return out


class Children:
    """Свой поток опрашивает дерево процессов, пока есть правило с children; новый набор имён — on_change
    (маршрутизацию пересчитать). Имя остаётся в правиле, пока жив предок, при котором его видели: короткий потомок,
    которого запускают снова и снова (git у IDE), идёт по правилу с тех пор, как опрос его застал.
    Первые соединения нового потомка, до опроса, идут по другим правилам; после пересчёта их закрывает Reconnect."""

    def __init__(self, on_change: Callable[[], None]) -> None:
        self._on_change = on_change
        self._specs: list[Spec] = []
        self._tree: dict[int, Node] = {}
        self._seen: dict[tuple[str, str], set[_Key]] = {}
        self._rule_names: dict[str, list[str]] = {}  # id правила → имена exe потомков: последний набор
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._watch: threading.Thread | None = None
        self._closed = False

    def update(self, specs: list[Spec]) -> dict[str, list[str]]:
        """Правила (пусто — маршрутизация выключена) → имена exe потомков по id правила. Другие правила — заново
        по последнему опросу, следующий опрос — сразу."""
        with self._lock:
            if specs != self._specs:
                self._specs, self._seen = specs, {}
                self._merge(_inherit(specs, self._tree))
                self._wake.set()
            if any(s.children for s in specs) and not (self._watch and self._watch.is_alive()):
                self._watch = threading.Thread(target=self._poll, name="children", daemon=True)
                self._watch.start()
            self._rule_names = self._by_rule()
            return self._rule_names

    def close(self) -> None:
        self._closed = True
        self._wake.set()

    def _merge(self, found: dict[tuple[str, str], set[_Key]]) -> None:
        """Найденное — к прежнему; предок завершился — имя уходит."""
        for k, anc in found.items():
            self._seen.setdefault(k, set()).update(anc)
        alive = {(pid, n.started) for pid, n in self._tree.items()}
        self._seen = {k: live for k, anc in self._seen.items() if (live := anc & alive)}

    def _by_rule(self) -> dict[str, list[str]]:
        """Имя в двух правилах — в первом по порядку: sing-box проверяет его первым."""
        order = {s.rule_id: i for i, s in enumerate(self._specs)}
        first: dict[str, str] = {}
        for rule_id, name in sorted(self._seen, key=lambda k: order.get(k[0], len(order))):
            first.setdefault(name, rule_id)
        out: dict[str, list[str]] = {}
        for name, rule_id in sorted(first.items()):
            out.setdefault(rule_id, []).append(name)
        return out

    def _poll(self) -> None:
        while not self._closed:
            self._wake.wait(_EVERY)
            self._wake.clear()
            if self._step():
                self._on_change()

    def _step(self) -> bool:
        """Опрос дерева; True — набор имён изменился (до следующего update не сообщается снова)."""
        if not any(s.children for s in self._specs):
            with self._lock:
                self._tree = {}
            return False
        tree = processes.tree()
        with self._lock:
            if self._closed or tree == self._tree:  # процессы те же — разбирать нечего (почти каждый опрос)
                return False
            self._tree = tree
            self._merge(_inherit(self._specs, tree))
            names = self._by_rule()
            changed, self._rule_names = names != self._rule_names, names
            return changed
