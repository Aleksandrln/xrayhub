"""Страница «Правила»: маршрутизация по приложениям через sing-box — правила, переключатель, статус."""
from __future__ import annotations

from typing import TYPE_CHECKING

from app.models import Rule
from engine.singconf import BLOCK, DIRECT
from gui.kit.texts import T
from gui.kit.ui import Rows
from gui.present import rule_action, tun_status

if TYPE_CHECKING:
    from gui.window import MainWindow


def _short(items: list) -> str:
    return ", ".join(map(str, items))


class RulesPage:
    def __init__(self, win: "MainWindow") -> None:
        self._win = win
        self._rows = Rows()
        self._selected: str | None = None
        win.ui.Rules.rows = self._rows
        win.bind(win.ui.Rules, add=self._on_add, edit=self._on_edit, duplicate=self._on_duplicate,
                 remove=self._on_delete, up=self._on_up, down=self._on_down, routing_changed=win.on_set_routing,
                 default_changed=self._on_default, select=self._on_select, open=self._on_open, menu=self._on_menu,
                 toggle=self._on_toggle)

    def rebuild(self) -> None:
        rules = self._win.ctrl.store.rules
        if self._selected not in {r.id for r in rules}:
            self._selected = None
        self.refresh()

    def refresh(self) -> None:
        """Состояние sing-box и куда сейчас идёт трафик каждого правила."""
        ctrl, g = self._win.ctrl, self._win.ui.Rules
        s = ctrl.store.settings
        g.routing = s.routing_enabled
        g.default_action = 1 if s.default_action == BLOCK else 0
        text, tone = tun_status(ctrl)
        g.status, g.status_tone = text, tone
        rows = []
        for r in ctrl.store.rules:
            action, tone = rule_action(ctrl, r)
            rows.append({"id": r.id, "name": r.name or T.rules.unnamed, "apps": _short(r.processes) or T.rules.any,
                         "hosts": _short(r.domains + r.ip_cidr), "ports": _short(r.ports), "action": action,
                         "tone": tone, "enabled": r.enabled, "selected": r.id == self._selected})
        self._rows.show(rows)

    def _current(self) -> Rule | None:
        return self._win.ctrl.store.rule(self._selected) if self._selected else None

    # --- обработчики ---

    def _on_select(self, rule_id: str) -> None:
        self._selected = rule_id
        self.refresh()

    def _on_open(self, rule_id: str) -> None:
        self._on_select(rule_id)
        self._on_edit()

    def _on_toggle(self, rule_id: str, on: bool) -> None:
        self._win.ctrl.set_rule_enabled(rule_id, on)

    def _on_default(self, index: int) -> None:
        self._win.ctrl.set_default_action(BLOCK if index == 1 else DIRECT)

    def _on_add(self) -> None:
        self._win.dialogs.rule(self._on_save)

    def _on_edit(self) -> None:
        if rule := self._current():
            self._win.dialogs.rule(self._on_save, rule)

    def _on_save(self, rule: Rule) -> None:
        self._selected = rule.id
        self._win.ctrl.save_rule(rule)

    def _on_duplicate(self) -> None:
        if (rule := self._current()) and (copy := self._win.ctrl.duplicate_rule(rule.id)):
            self._selected = copy.id
            self.refresh()

    def _on_delete(self) -> None:
        if rule := self._current():
            self._win.confirm(T.rules.delete_title, T.rules.delete_ask.format(name=rule.name or T.rules.unnamed),
                              self._on_delete_confirmed)

    def _on_delete_confirmed(self) -> None:
        if rule := self._current():
            self._win.ctrl.remove_rule(rule.id)

    def _on_up(self) -> None:
        if rule := self._current():
            self._win.ctrl.move_rule(rule.id, -1)

    def _on_down(self) -> None:
        if rule := self._current():
            self._win.ctrl.move_rule(rule.id, 1)

    def _on_menu(self, rule_id: str) -> None:
        self._on_select(rule_id)
        self._win.menu([
            (T.rules.menu_edit, self._on_edit),
            (T.rules.menu_duplicate, self._on_duplicate),
            (T.rules.menu_up, self._on_up),
            (T.rules.menu_down, self._on_down),
            "-",
            (T.rules.menu_delete, self._on_delete),
        ])
