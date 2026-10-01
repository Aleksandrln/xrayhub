"""Страница «Правила»: маршрутизация по приложениям через sing-box — таблица правил, переключатель, статус."""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox
from typing import TYPE_CHECKING

from app.models import Rule
from engine.singconf import BLOCK, DIRECT
from gui.dialogs import RuleDialog
from gui.kit.cache import Cache
from gui.kit.texts import T
from gui.kit.theme import ACCENT, BG, BORDER, CARD, MUTED, ROW_ACTIVE, TEXT, px, ttk_style
from gui.kit.widgets import ScrollFrame, bind_tree, combo, frame, header, label, popup, switch
from gui.present import action_name, rule_action, tun_status

if TYPE_CHECKING:
    from gui.window import MainWindow

# Колонки таблицы: ширина в символах (одинаковая у заголовка и строк — колонки выравниваются).
_RULE_COLUMNS = ((T.rules.col_name, 20), (T.rules.col_apps, 28), (T.rules.col_hosts, 24), (T.rules.col_ports, 12))
_SWITCH_W = 56


def _short(items: list, width: int, empty: str = "") -> str:
    text = ", ".join(map(str, items)) or empty
    return text if len(text) <= width else text[:width - 1] + "…"


class _RuleRow(tk.Frame):
    def __init__(self, master, page: "RulesPage", rule: Rule) -> None:
        super().__init__(master, bg=CARD, cursor="hand2")
        self.page, self.rule = page, rule
        self.cache = Cache()
        self.build()

    def build(self) -> None:
        r = self.rule
        self.bar = frame(self, width=px(3))
        self.bar.pack(side="left", fill="y")
        cell = frame(self, width=px(_SWITCH_W))
        cell.pack(side="left", fill="y")
        cell.pack_propagate(False)
        self.enabled = tk.BooleanVar(value=r.enabled)
        self.switch = switch(cell, self.enabled, self.on_toggle)
        self.switch.pack(side="left", padx=px(8, 0))
        texts = (r.name or T.rules.unnamed, _short(r.processes, 40, T.rules.any),
                 _short(r.domains + r.ip_cidr, 34), _short(r.ports, 16))
        self.cells = [cell]
        for (_, width), text in zip(_RULE_COLUMNS, texts):
            self.cells.append(label(self, text, 9, TEXT if r.enabled else MUTED, width=width, anchor="w"))
            self.cells[-1].pack(side="left", pady=px(9))
        self.action = label(self, "", 9, anchor="w")
        self.action.pack(side="left", fill="x", expand=True)
        self.cells.append(self.action)
        bind_tree(self, "<Button-1>", self.on_click)
        bind_tree(self, "<Double-Button-1>", self.on_double_click)
        bind_tree(self, "<Button-3>", self.on_menu)

    def paint(self, selected: bool) -> None:
        bg = ROW_ACTIVE if selected else CARD
        for w in (self, *self.cells):
            self.cache.set(w, bg=bg)
        self.cache.set(self.bar, bg=ACCENT if selected else bg)
        self.cache.set(self.switch, style=ttk_style(bg, "Switch.TCheckbutton"))

    def refresh(self) -> None:
        text, color = rule_action(self.page._win.ctrl, self.rule)
        self.cache.set(self.action, text=text, fg=color)

    # --- обработчики ---

    def on_toggle(self) -> None:
        self.page._win.ctrl.set_rule_enabled(self.rule.id, self.enabled.get())

    def on_click(self, _e=None) -> None:
        self.page._on_select(self.rule.id)

    def on_double_click(self, _e=None) -> None:
        self.page._on_select(self.rule.id)
        self.page._on_edit()

    def on_menu(self, _e=None) -> None:
        self.page._on_select(self.rule.id)
        self.page._on_menu()


class RulesPage(tk.Frame):
    def __init__(self, master, win: "MainWindow") -> None:
        super().__init__(master, bg=BG)
        self._win = win
        self._rows: dict[str, _RuleRow] = {}
        self._selected: str | None = None
        self._props = Cache()
        self._build()

    # --- построение ---

    def _build(self) -> None:
        header(self, T.rules.title, (T.rules.add, self._on_add, "accent"), (T.rules.edit, self._on_edit),
               (T.rules.duplicate, self._on_duplicate), (T.rules.delete, self._on_delete),
               ("", self._on_up, "", "up", T.rules.up), ("", self._on_down, "", "down", T.rules.down)
               ).pack(fill="x", padx=px(18), pady=px(16, 10))

        bar = frame(self, CARD)
        bar.pack(fill="x", padx=px(18), pady=px(0, 10))
        self._routing = tk.BooleanVar(value=self._win.ctrl.store.settings.routing_enabled)
        switch(bar, self._routing, self._on_routing).pack(side="left", padx=px(12, 4), pady=px(10))
        label(bar, T.tun.routing, bold=True).pack(side="left")
        self._dot = label(bar, "●")
        self._dot.pack(side="left", padx=px(14, 4))
        self._tun_text = label(bar, "", 9, MUTED, anchor="w", justify="left", wraplength=px(420))
        self._tun_text.pack(side="left", fill="x", expand=True)
        self._default = tk.StringVar()
        self._default_box = combo(bar, [action_name(DIRECT), action_name(BLOCK)], self._default, width=8)
        self._default_box.pack(side="right", padx=px(12))
        self._default_box.bind("<<ComboboxSelected>>", self._on_default)
        label(bar, T.rules.default, 9, MUTED).pack(side="right")

        head = frame(self)
        head.pack(fill="x", padx=px(18, 28))
        frame(head, width=px(3 + _SWITCH_W)).pack(side="left")
        for caption, width in (*_RULE_COLUMNS, (T.rules.col_action, 0)):
            label(head, caption, 9, MUTED, width=width, anchor="w").pack(side="left", pady=px(0, 4))
        self._box = ScrollFrame(self)
        self._box.pack(fill="both", expand=True, padx=px(18, 0), pady=px(0, 12))
        self._empty = label(self._box.body, T.rules.empty, 9, MUTED, justify="left", wraplength=px(640))

    def rebuild(self) -> None:
        for row in self._rows.values():
            row.destroy()
        for w in self._box.body.winfo_children():
            if w is not self._empty:
                w.destroy()
        self._rows.clear()
        self._empty.pack_forget()
        rules = self._win.ctrl.store.rules
        if self._selected not in {r.id for r in rules}:
            self._selected = None
        for r in rules:
            row = _RuleRow(self._box.body, self, r)
            row.pack(fill="x", padx=px(0, 10))
            frame(self._box.body, BORDER, height=1).pack(fill="x", padx=px(0, 10))
            self._rows[r.id] = row
        if not rules:
            self._empty.pack(anchor="w", pady=px(10), padx=px(6))
        self._paint()
        self.refresh()

    def refresh(self) -> None:
        """Состояние sing-box и куда сейчас идёт трафик каждого правила."""
        s = self._win.ctrl.store.settings
        if self._routing.get() != s.routing_enabled:
            self._routing.set(s.routing_enabled)
        if self._default.get() != (default := action_name(s.default_action)):
            self._default.set(default)
        text, color = tun_status(self._win.ctrl)
        self._props.set(self._dot, fg=color)
        self._props.set(self._tun_text, text=text)
        for row in self._rows.values():
            row.refresh()

    def _paint(self) -> None:
        for rid, row in self._rows.items():
            row.paint(rid == self._selected)

    def _current(self) -> Rule | None:
        return self._win.ctrl.store.rule(self._selected) if self._selected else None

    # --- обработчики ---

    def _on_select(self, rule_id: str) -> None:
        self._selected = rule_id
        self._paint()

    def _on_routing(self) -> None:
        self._win.on_set_routing(self._routing.get())

    def _on_default(self, _e=None) -> None:
        self._win.ctrl.set_default_action(BLOCK if self._default.get() == action_name(BLOCK) else DIRECT)

    def _on_add(self) -> None:
        RuleDialog(self._win, self._win.ctrl, self._on_save)

    def _on_edit(self) -> None:
        if rule := self._current():
            RuleDialog(self._win, self._win.ctrl, self._on_save, rule)

    def _on_save(self, rule: Rule) -> None:
        self._selected = rule.id
        self._win.ctrl.save_rule(rule)

    def _on_duplicate(self) -> None:
        if (rule := self._current()) and (copy := self._win.ctrl.duplicate_rule(rule.id)):
            self._selected = copy.id

    def _on_delete(self) -> None:
        rule = self._current()
        if rule and messagebox.askyesno(T.rules.delete_title, T.rules.delete_ask.format(
                name=rule.name or T.rules.unnamed), parent=self._win):
            self._win.ctrl.remove_rule(rule.id)

    def _on_up(self) -> None:
        if rule := self._current():
            self._win.ctrl.move_rule(rule.id, -1)

    def _on_down(self) -> None:
        if rule := self._current():
            self._win.ctrl.move_rule(rule.id, 1)

    def _on_menu(self) -> None:
        popup(self, [
            (T.rules.menu_edit, self._on_edit),
            (T.rules.menu_duplicate, self._on_duplicate),
            (T.rules.menu_up, self._on_up),
            (T.rules.menu_down, self._on_down),
            "-",
            (T.rules.menu_delete, self._on_delete),
        ])
