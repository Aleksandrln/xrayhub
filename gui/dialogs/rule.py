"""Диалог правила: приложения (из запущенных или файл exe), домены, IP, порты, действие; «Новая группа…» — группа
с выбранным сервером и свободным портом, создаётся включённой при сохранении."""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace
from pathlib import PureWindowsPath
from typing import TYPE_CHECKING

import slint

from app.state.models import GROUP, Rule
from common.parser.models import Server
from app.state.rules import app_name
from engine.routing.plan import BLOCK, DIRECT
from common.texts import T
from gui.kit.flags import flag
from gui.kit.theme import split_flag
from gui.present import action_name, group_choice, rule_target, rule_title
from .picker import AppPicker

_NEW = "new"  # действие «Новая группа…»

if TYPE_CHECKING:
    from gui.window import MainWindow
    from .layer import Dialogs


def _split(text: str) -> list[str]:
    return [x for x in re.split(r"[\s,;]+", text) if x]


def _apps_title(procs: list[str]) -> str:
    """Имя новой группы по приложениям правила: имена exe без .exe через запятую."""
    names = {}
    for p in procs:
        n = PureWindowsPath(p).name
        names.setdefault(n.lower().removesuffix(".exe"), n[:-4] if n.lower().endswith(".exe") else n)
    return ", ".join(n for n in names.values() if n)


def _proc_lines(text: str) -> list[str]:
    return [x.strip().strip('"') for x in text.splitlines() if x.strip().strip('"')]


class RuleDialog:
    def __init__(self, win: MainWindow, layer: Dialogs, picker: AppPicker) -> None:
        self._win = win
        self._g = win.ui.Dialogs
        self._layer = layer
        self._picker = picker
        self._apps = False  # окно из «+» группы (open, apps)
        self._server: Server | None = None  # сервер новой группы
        win.bind(self._g, browse=self._on_browse, running=self._on_running, procs_edited=self._on_procs_edited,
                 new_server_pick=self._on_new_server_pick)

    def open(self, on_save: Callable[[Rule], None], rule: Rule | None = None, new: bool = False,
             apps: bool = False) -> None:
        """new — rule не из списка, а заполненные поля нового правила; apps — окно из «+» группы."""
        g, ctrl = self._g, self._win.ctrl
        r = rule or Rule()
        g.rule_name, g.procs = r.name, "\n".join(r.processes)
        g.domains, g.ip, g.ports = ", ".join(r.domains), ", ".join(r.ip_cidr), ", ".join(map(str, r.ports))
        groups = ctrl.store.groups
        choices = [(DIRECT, ""), (BLOCK, "")] + [(GROUP, x.id) for x in groups] + [(_NEW, "")]  # (action, group_id)
        g.actions = slint.ListModel([action_name(DIRECT), action_name(BLOCK)] + [group_choice(x) for x in groups]
                                    + [T.rule_dialog.new_group])
        g.action_new, g.new_group = len(choices) - 1, ""
        self._show_server(None)
        current = (r.action, r.group_id if r.action == GROUP else "")
        g.action = choices.index(current) if current in choices else -1
        self._apps = apps
        self._on_procs_edited()
        edit = rule is not None and not new
        self._layer.open("rule", T.rule_dialog.title_edit if edit else T.rule_dialog.title_new,
                         T.dialog.save if edit else T.dialog.add, lambda: self._on_ok(r, choices, on_save))

    def _add_process(self, name: str) -> None:
        lines = [x.strip() for x in self._g.procs.splitlines() if x.strip()]
        if name.lower() not in {x.lower() for x in lines}:
            lines.append(name)
        self._g.procs = "\n".join(lines)
        self._on_procs_edited()

    def _taken(self) -> str:
        """По строке на введённый exe, у которого уже есть включённое правило: куда он идёт сейчас (Rules.add_apps
        перенесёт его в новое правило)."""
        ctrl = self._win.ctrl
        out = []
        for exe in dict.fromkeys(app_name(p.strip().strip('"')) for p in self._g.procs.splitlines() if p.strip()):
            if (r := ctrl.store.rules.for_app(exe)) and r.enabled:
                target = rule_target(ctrl, r)["target"]
                out.append(T.rule_dialog.app_taken_rule.format(exe=exe, target=target, rule=rule_title(r))
                           if len(r.processes) > 1 else T.rule_dialog.app_taken.format(exe=exe, target=target))
        return "\n".join(out)

    # --- обработчики ---

    def _on_ok(self, r: Rule, choices: list[tuple[str, str]], on_save: Callable[[Rule], None]) -> None:
        g = self._g
        if not 0 <= g.action < len(choices):
            self._layer.error(T.rule_dialog.no_action)
            return
        action, group_id = choices[g.action]
        ports = [int(p) if p.isdigit() else p for p in _split(g.ports)]
        domains = [d.lower().removeprefix("*") for d in _split(g.domains)]
        rule = replace(r, name=g.rule_name.strip(), processes=_proc_lines(g.procs), domains=domains,
                       ip_cidr=_split(g.ip), ports=ports, action=action, group_id=group_id)
        ctrl = self._win.ctrl
        if err := ctrl.rules.check(replace(rule, action=DIRECT) if action == _NEW else rule):
            self._layer.error(err)
            return
        if action == _NEW:
            if not self._server:
                self._layer.error(T.rule_dialog.no_server)
                return
            name = g.new_group.strip() or rule.name or _apps_title(rule.processes)
            rule = replace(rule, action=GROUP, group_id=ctrl.groups.new(self._server, name, auto_port=True).id)
        self._layer.close()
        on_save(rule)

    def _show_server(self, server: Server | None) -> None:
        self._server = server
        cc, name = split_flag(server.name) if server else ("", "")
        self._g.new_server, self._g.new_flag, self._g.new_has_flag = name or (server.name if server else ""), \
            flag(cc), bool(cc)

    def _on_new_server_pick(self) -> None:
        self._layer.server(self._show_server)

    def _on_browse(self) -> None:
        self._win.pick_exe(T.rule_dialog.title_new, self._on_picked_exe)

    def _on_picked_exe(self, path: str) -> None:
        self._add_process(PureWindowsPath(path).name)

    def _on_procs_edited(self) -> None:
        """Окно из «+» группы: под полем — exe, которые перейдут из других правил. new_apps — подсказка имени
        новой группы."""
        self._g.procs_note = self._taken() if self._apps else ""
        self._g.new_apps = _apps_title(_proc_lines(self._g.procs))

    def _on_running(self) -> None:
        self._picker.open(self._on_running_picked)

    def _on_running_picked(self, name: str) -> None:
        self._add_process(name)
