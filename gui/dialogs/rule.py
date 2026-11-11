"""Диалог правила: приложения (из запущенных или файл exe), домены, IP, порты, действие."""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace
from pathlib import PureWindowsPath
from typing import TYPE_CHECKING

import slint

from app.state.models import GROUP, Rule
from engine.routing.plan import BLOCK, DIRECT
from common.texts import T
from gui.present import action_name, group_choice
from .picker import AppPicker

if TYPE_CHECKING:
    from gui.window import MainWindow
    from .layer import Dialogs


def _split(text: str) -> list[str]:
    return [x for x in re.split(r"[\s,;]+", text) if x]


class RuleDialog:
    def __init__(self, win: MainWindow, layer: Dialogs, picker: AppPicker) -> None:
        self._win = win
        self._g = win.ui.Dialogs
        self._layer = layer
        self._picker = picker
        win.bind(self._g, browse=self._on_browse, running=self._on_running)

    def open(self, on_save: Callable[[Rule], None], rule: Rule | None = None, new: bool = False,
             apps: bool = False) -> None:
        """new — rule не из списка, а заполненные поля нового правила; apps — без приложений не сохраняется."""
        g, ctrl = self._g, self._win.ctrl
        r = rule or Rule()
        g.rule_name, g.procs = r.name, "\n".join(r.processes)
        g.domains, g.ip, g.ports = ", ".join(r.domains), ", ".join(r.ip_cidr), ", ".join(map(str, r.ports))
        groups = ctrl.store.groups
        choices = [(DIRECT, ""), (BLOCK, "")] + [(GROUP, x.id) for x in groups]  # (action, group_id) пунктов
        g.actions = slint.ListModel([action_name(DIRECT), action_name(BLOCK)] + [group_choice(x) for x in groups])
        current = (r.action, r.group_id if r.action == GROUP else "")
        g.action = choices.index(current) if current in choices else -1
        edit = rule is not None and not new
        self._layer.open("rule", T.rule_dialog.title_edit if edit else T.rule_dialog.title_new,
                         T.dialog.save if edit else T.dialog.add, lambda: self._on_ok(r, choices, on_save, apps))

    def _add_process(self, name: str) -> None:
        lines = [x.strip() for x in self._g.procs.splitlines() if x.strip()]
        if name.lower() not in {x.lower() for x in lines}:
            lines.append(name)
        self._g.procs = "\n".join(lines)

    # --- обработчики ---

    def _on_ok(self, r: Rule, choices: list[tuple[str, str]], on_save: Callable[[Rule], None], apps: bool) -> None:
        g = self._g
        if not 0 <= g.action < len(choices):
            self._layer.error(T.rule_dialog.no_action)
            return
        action, group_id = choices[g.action]
        ports = [int(p) if p.isdigit() else p for p in _split(g.ports)]
        domains = [d.lower().removeprefix("*") for d in _split(g.domains)]
        rule = replace(r, name=g.rule_name.strip(),
                       processes=[x.strip().strip('"') for x in g.procs.splitlines() if x.strip().strip('"')],
                       domains=domains, ip_cidr=_split(g.ip), ports=ports, action=action, group_id=group_id)
        if apps and not rule.processes:
            self._layer.error(T.rule_dialog.no_apps)
            return
        if err := self._win.ctrl.rules.check(rule):
            self._layer.error(err)
            return
        self._layer.close()
        on_save(rule)

    def _on_browse(self) -> None:
        self._win.pick_exe(T.rule_dialog.title_new, self._on_picked_exe)

    def _on_picked_exe(self, path: str) -> None:
        self._add_process(PureWindowsPath(path).name)

    def _on_running(self) -> None:
        self._picker.open(self._on_running_picked)

    def _on_running_picked(self, name: str) -> None:
        self._add_process(name)
