"""Дочерние процессы приложений правил и известные программы. sing-box сравнивает только имя или путь exe соединения,
о родителе не знает: потомок без своего правила попадает в правило предка именем своего exe в условиях
(Route.processes). С Settings.block_unknown, пока действует правило с children, программа, которой нет среди
известных, вместо «Все остальные» получает отказ, пока опрос её не застанет (engine/singbox/config._unknown_rules)."""
from __future__ import annotations

import math
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from common import processes
from common.events import Event
from common.processes import Node
from common.texts import T
from engine.singbox import rules

if TYPE_CHECKING:
    from app.controller import PostEvent

_KNOWN_FOR = 600.0  # с: завершившаяся программа ещё столько известна — короткие утилиты (git, curl) не ждут каждый раз
_SETTLE = 1.0  # с: потомок известен через столько после передачи в правило (update): sing-box перечитал слот, с запасом

type _Key = tuple[int, float]  # процесс: pid и время запуска

INHERITED, BY_NAME = "inherited", "by_name"  # Origin.kind


@dataclass(frozen=True)
class Spec:
    """Правило приложений: действующие — в порядке проверки, затем недействующие (выключено или его группа)
    с children=False: процесс со своим правилом, даже недействующим, и его потомки не наследуют."""
    rule_id: str
    processes: tuple[str, ...]
    children: bool


@dataclass(frozen=True)
class Origin:
    """Как процесс попал в правило (Children.origins). kind: INHERITED — потомок программы этого правила; BY_NAME —
    только по имени exe; "" — имя не унаследовано или предки неизвестны. by_parent — у BY_NAME: правило с children
    ближайшего предка со своим правилом (имя есть и в нём, но sing-box получил его в правиле выше)."""
    kind: str = ""
    by_parent: str = ""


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


def _inherit(specs: list[Spec], tree: dict[int, Node]) -> tuple[dict[tuple[str, str], set[_Key]], dict[_Key, Spec]]:
    """Потомки без своего правила: (id правила, имя exe в нижнем регистре) → предки с этим правилом; и процессы
    со своим правилом → правило. Правило процесса — первое, под которое подходит путь exe (как в sing-box; пути
    нет — имя, правило с путём тогда не подходит). Решает ближайший предок с правилом: без children у его правила
    потомки не наследуют."""
    compiled = [(s, [re.compile(p) for p in rules.process_rule(list(s.processes))["process_path_regex"]])
                for s in specs]
    by_exe: dict[str, Spec | None] = {}  # путь (имя) → правило: копий одного exe много

    def owner(n: Node) -> Spec | None:
        exe = n.path or n.name
        if exe not in by_exe:
            by_exe[exe] = next((s for s, pats in compiled if exe and any(p.search(exe) for p in pats)), None)
        return by_exe[exe]

    owners: dict[int, Spec | None] = {}
    owned: dict[_Key, Spec] = {}
    for pid, n in tree.items():
        if spec := owner(n):
            owned[(pid, n.started)] = spec
        owners[pid] = spec
    out: dict[tuple[str, str], set[_Key]] = {}
    for pid, n in tree.items():
        if n.name and not owners[pid] and (anc := _ancestor(pid, tree, owners)) and (spec := owners[anc]).children:
            out.setdefault((spec.rule_id, n.name.lower()), set()).add((anc, tree[anc].started))
    return out, owned


class Children:
    """Свой поток опрашивает дерево процессов раз в every с (Settings.process_poll), пока есть правило с children.
    Новый набор имён потомков — on_change (пересчитать маршрутизацию), известных программ — on_known. Процессы те же
    и сроки (_SETTLE, _KNOWN_FOR) не подошли — опрос ничего не считает.

    Имя потомка остаётся в правиле, пока жив предок, при котором его видели: короткий потомок, которого запускают
    снова и снова (git у IDE), идёт по правилу сразу. Соединения нового потомка до опроса идут по другим правилам
    (их закрывает Reconnect), с hold — вместо «Все остальные» отказ.

    Известные — запущенные и завершившиеся за _KNOWN_FOR, кроме потомков, ещё не переданных в правило или переданных
    меньше _SETTLE назад: пока sing-box не перечитал слот, потомку — отказ, а не «Все остальные». Сбой опроса известных
    не расширяет: новые программы остаются без сети, ошибка — событие error."""

    def __init__(self, on_change: Callable[[], None], on_known: Callable[[list[str] | None], None],
                 post_event: PostEvent) -> None:
        self._on_change, self._on_known, self._post_event = on_change, on_known, post_event
        self._specs: list[Spec] = []
        self._hold = False
        self._every = 2.0  # с: опрос
        self._tree: dict[int, Node] = {}
        self._seen: dict[tuple[str, str], set[_Key]] = {}
        self._owned: dict[_Key, Spec] = {}  # процессы со своим правилом по последнему опросу → правило
        self._rule_names: dict[str, list[str]] = {}  # id правила → имена exe потомков: последний набор
        self._given: dict[str, float] = {}  # имя потомка → когда update передал его в правило (time.monotonic)
        self._gone: dict[str, float] = {}  # имя завершившейся программы → когда пропала (time.monotonic)
        self._known: list[str] | None = None  # последний набор on_known; None — известна любая
        self._due = math.inf  # time.monotonic: подходит срок _SETTLE или _KNOWN_FOR — known пересчитать
        self._failed = False  # опрос не удался, ошибка показана
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._watch: threading.Thread | None = None
        self._closed = False

    def update(self, specs: list[Spec], hold: bool, every: float) -> dict[str, list[str]]:
        """Правила (пусто — маршрутизация выключена), отказ неизвестным (hold) и интервал опроса → имена exe потомков
        по id правила. Другие правила — заново по последнему опросу, следующий опрос — сразу. Опроса ещё не было —
        дерево читается здесь: иначе до первого опроса известных нет. Отказ действует, только пока есть правило
        с children: без наследования он лишь задержал бы новую программу."""
        if any(s.children for s in specs) and not self._tree:
            tree = processes.tree()
            with self._lock:
                self._refresh(tree, time.monotonic())
        with self._lock:
            if specs != self._specs:
                self._specs, self._seen = specs, {}
                self._merge(*(_inherit(specs, self._tree) if self.inheriting() else ({}, {})))
                self._wake.set()
            if every != self._every:
                self._every = every
                self._wake.set()
            self._hold = hold and self.inheriting()
            if self.inheriting() and not (self._watch and self._watch.is_alive()):
                self._watch = threading.Thread(target=self._poll, name="children", daemon=True)
                self._watch.start()
            self._rule_names = self._by_rule()
            now = time.monotonic()
            self._given = {n: self._given.get(n, now) for names in self._rule_names.values() for n in names}
            self._send_known()
            return self._rule_names

    def close(self) -> None:
        self._closed = True
        self._wake.set()

    def origins(self, procs: list[tuple[str, str, tuple[_Key, ...]]]) -> list[Origin]:
        """Как процессы попали в правила, пакетом под одной блокировкой: (id правила, имя exe в нижнем регистре,
        предки — processes.lineage) → Origin. Решает ближайший предок со своим правилом, как в _inherit."""
        with self._lock:
            return [self._origin(*p) for p in procs]

    def _origin(self, rule_id: str, name: str, parents: tuple[_Key, ...]) -> Origin:
        if not parents or (rule_id, name) not in self._seen:
            return Origin()
        spec = next((s for k in parents if (s := self._owned.get(k))), None)
        if spec and spec.children and spec.rule_id == rule_id:
            return Origin(INHERITED)
        return Origin(BY_NAME, spec.rule_id if spec and spec.children else "")

    def inheriting(self) -> bool:
        """Есть действующее правило с children: только тогда опрашивается дерево и нужны предки процессов."""
        return any(s.children for s in self._specs)

    def _merge(self, found: dict[tuple[str, str], set[_Key]], owned: dict[_Key, Spec]) -> None:
        """Найденное — к прежнему; предок завершился — имя уходит."""
        self._owned = owned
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

    def _refresh(self, tree: dict[int, Node], now: float) -> bool:
        """Новое дерево: завершившиеся программы — в _gone, потомки — заново. True — имена потомков изменились."""
        old = {n.name.lower() for n in self._tree.values() if n.name}
        new = {n.name.lower() for n in tree.values() if n.name}
        self._gone.update(dict.fromkeys(old - new, now))
        for name in new:
            self._gone.pop(name, None)
        self._tree = tree
        if self.inheriting():
            self._merge(*_inherit(self._specs, tree))
        names = self._by_rule()
        changed, self._rule_names = names != self._rule_names, names
        return changed

    def _send_known(self) -> None:
        """Известные сейчас, если набор другой, — on_known. Под блокировкой: наборы из update и опроса уходят
        в том порядке, в каком посчитаны (on_known только ставит запись в очередь)."""
        known, self._due = None, math.inf
        if self._hold:
            now = time.monotonic()
            settle = {name: self._given.get(name, now) + _SETTLE for _, name in self._seen}
            inherited = {name for name, at in settle.items() if at > now}
            running = {n.name.lower() for n in self._tree.values() if n.name}
            known = sorted((running | self._gone.keys()) - inherited)
            self._due = min([*(settle[n] for n in inherited), *(at + _KNOWN_FOR for at in self._gone.values())],
                            default=math.inf)
        if known != self._known:
            self._known = known
            self._on_known(known)

    def _poll(self) -> None:
        while not self._closed:
            self._wake.wait(self._every)
            self._wake.clear()
            try:
                changed = self._step()
            except Exception as e:  # noqa: BLE001 — опрос продолжается, известные программы остаются прежними
                if not self._failed:
                    self._failed = True
                    self._post_event(Event.ERROR, T.singbox.processes_failed.format(error=e))
                continue
            self._failed = False
            if changed:
                self._on_change()

    def _step(self) -> bool:
        """Опрос дерева; True — набор имён потомков изменился (до следующего update не сообщается снова)."""
        if not self.inheriting():
            with self._lock:
                self._tree, self._gone, self._owned = {}, {}, {}
            return False
        tree, now = processes.tree(), time.monotonic()
        with self._lock:
            if self._closed or tree is self._tree and now < self._due:  # почти всегда
                return False
            changed = self._refresh(tree, now) if tree is not self._tree else False
            expired = [name for name, at in self._gone.items() if now - at >= _KNOWN_FOR]
            for name in expired:
                del self._gone[name]
            self._send_known()
        return changed
