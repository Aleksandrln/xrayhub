"""Приложения автогрупп: меню приложения, перенос (меню, перетаскивание чипа, режим выбора), «+ Приложение»,
«Убрать правило». Каждый перенос — тост с «Вернуть»."""
from __future__ import annotations

from pathlib import PureWindowsPath
from typing import TYPE_CHECKING

from app.controller import AutoChange
from app.models import Group
from common import winapi
from common.parser.models import Server
from gui.kit.menu import Item, Label, MenuItem
from gui.kit.texts import T
from gui.kit.theme import GREEN, plain
from gui.present import apps_text, group_title, rule_target, rule_title
from .shared import auto_entry, group_entry, undo_auto

if TYPE_CHECKING:
    from gui.window import MainWindow

_SEARCH_FROM = 7  # автогрупп в меню переноса, с которых над ними поле поиска


class Apps:
    def __init__(self, win: MainWindow) -> None:
        self._win = win
        self._picked: set[str] | None = None  # режим выбора: id отмеченных правил; None — режим выключен
        win.bind(win.ui.Groups, app_menu=self._on_app_menu, add_app=self._on_add_app, open_rules=self._on_open_rules,
                 drop=self._on_drop, drop_new=self._on_drop_new, pick_app=self._on_pick_app,
                 select_cancel=self._on_select_cancel, select_move=self._on_select_move)

    def picked(self, autos: list[Group]) -> set[str] | None:
        """Отмеченные в режиме выбора: правила, ушедшие из автогрупп, снимаются, без автогрупп режим выключается."""
        if self._picked is not None:
            store = self._win.ctrl.store
            self._picked = {r.id for g in autos for r in store.rules_of(g)} & self._picked if autos else None
        return self._picked

    def stop(self) -> None:
        """Режим выбора выключен; перерисовку делает вызывающий."""
        self._picked = None

    def _move_items(self, rule_ids: list[str], skip: str, query: str = "") -> list[MenuItem]:
        """Куда перенести приложения: автогруппы (кроме skip; с поиском — подходящие под query),
        «Другой сервер… ▸», «В обычную группу ▸»."""
        ctrl = self._win.ctrl
        autos = [g for g in ctrl.store.auto_groups() if g.id != skip]
        shown = [g for g in autos if query.strip().lower() in group_title(g).lower()]
        groups = [Item(**group_entry(ctrl, g, False), action=lambda g=g: self._on_move(rule_ids, g.id))
                  for g in ctrl.store.manual_groups()]
        return [
            bool(autos) and Label(T.groups.to_auto),
            *[Item(**auto_entry(ctrl, g, True), action=lambda g=g: self._on_move(rule_ids, g.id)) for g in shown],
            Item(T.groups.other_server, lambda: self._on_move_panel(rule_ids, skip), "swap", panel=True),
            Item(T.groups.to_group, groups, "grid"),
        ]

    def _app_items(self, group_id: str, rule_id: str, query: str = "") -> list[MenuItem]:
        """Меню приложения: другие автогруппы — перенос в один клик, затем выбор нескольких и «Убрать правило»."""
        return [
            *self._move_items([rule_id], group_id, query),
            "-",
            Item(T.groups.select_many, lambda: self._on_select_start(rule_id), "select"),
            Item(T.groups.app_remove, lambda: self._on_app_remove(rule_id), "close", T.groups.app_remove_hint,
                 danger=True),
        ]

    def _searchable(self, skip: str) -> bool:
        """Автогрупп в меню столько, что над ними нужен поиск."""
        return sum(g.id != skip for g in self._win.ctrl.store.auto_groups()) >= _SEARCH_FROM

    def _moved(self, change: AutoChange, target: Group | None) -> None:
        """Тост переноса: «exe → цель», с удалённым источником, «Перенесено N приложений → цель». Режим выбора
        завершается."""
        store = self._win.ctrl.store
        self._picked = None
        name = group_title(target) if target else ""
        apps = [rule_title(r) for rule_id, *_ in change.targets if (r := store.rule(rule_id))]
        gone = [group_title(old) for _, old in change.groups if not store.group(old.id)]
        if len(apps) > 1:
            text = T.groups.moved_n.format(apps=apps_text(len(apps)), target=name)
        elif gone:
            text = T.groups.moved_gone.format(what=apps[0], target=name, source=gone[0])
        else:
            text = T.groups.moved.format(what=apps[0] if apps else "", target=name)
        undo_auto(self._win, text, change)
        self._win.groups.refresh()

    # --- обработчики: перенос ---

    def _on_app_menu(self, group_id: str, rule_id: str) -> None:
        store = self._win.ctrl.store
        if not store.group(group_id) or not (r := store.rule(rule_id)):
            return
        search = (lambda q: self._on_app_search(group_id, rule_id, q)) if self._searchable(group_id) else None
        self._win.menu(self._app_items(group_id, rule_id), rule_title(r), search=search)

    def _on_app_search(self, group_id: str, rule_id: str, query: str) -> list[MenuItem]:
        return self._app_items(group_id, rule_id, query)

    def _on_move_panel(self, rule_ids: list[str], group_id: str) -> None:
        """«Другой сервер…»: у одной автогруппы — сначала быстрые, без неё — серверы по подпискам."""
        self._win.dialogs.auto_server(self._win.ctrl.store.group(group_id),
                                      lambda s: self._on_move_server(rule_ids, s), False)

    def _on_move_server(self, rule_ids: list[str], server: Server) -> None:
        ctrl = self._win.ctrl
        if change := ctrl.move_to_server(rule_ids, server):
            self._moved(change, ctrl.store.auto_group(server))

    def _on_move(self, rule_ids: list[str], group_id: str) -> None:
        ctrl = self._win.ctrl
        if change := ctrl.move_apps(rule_ids, group_id):
            self._moved(change, ctrl.store.group(group_id))

    def _on_drop(self, rule_id: str, group_id: str) -> None:
        """Бросок чипа: вне автогруппы и на свою — ничего."""
        r = self._win.ctrl.store.rule(rule_id)
        if group_id and r and r.group_id != group_id:
            self._on_move([rule_id], group_id)
        else:
            self._win.groups.refresh()  # строки не обновлялись, пока тянули

    def _on_drop_new(self, rule_id: str) -> None:
        """Бросок на пустое место: выбор сервера, приложение — в его автогруппу (новую, если её нет)."""
        self._win.groups.refresh()
        if self._win.ctrl.store.rule(rule_id):
            self._win.dialogs.auto_server(None, lambda s: self._on_move_server([rule_id], s), False)

    # --- обработчики: режим выбора ---

    def _on_select_start(self, rule_id: str) -> None:
        """Все автогруппы раскрыты, у приложений флажки; это приложение уже отмечено."""
        self._picked = {rule_id}
        self._win.groups.refresh()

    def _on_pick_app(self, rule_id: str) -> None:
        if self._picked is not None:
            self._picked ^= {rule_id}
            self._win.groups.refresh()

    def _on_select_cancel(self) -> None:
        self._picked = None
        self._win.groups.refresh()

    def _on_select_move(self) -> None:
        """«Перенести в ▾»: все автогруппы, «Другой сервер… ▸», «В обычную группу ▸»; приложения, уже стоящие
        в цели, пропускаются."""
        if not self._picked:
            return
        ids = [r.id for r in self._win.ctrl.store.rules if r.id in self._picked]
        search = (lambda q: self._on_select_search(ids, q)) if self._searchable("") else None
        self._win.menu(self._move_items(ids, ""), search=search)

    def _on_select_search(self, rule_ids: list[str], query: str) -> list[MenuItem]:
        return self._move_items(rule_ids, "", query)

    # --- обработчики: добавление и удаление ---

    def _on_app_remove(self, rule_id: str) -> None:
        """Без подтверждения: тост с «Вернуть»."""
        r = self._win.ctrl.store.rule(rule_id)
        if r and (change := self._win.ctrl.remove_app(rule_id)):
            undo_auto(self._win, T.groups.app_removed.format(app=rule_title(r)), change)

    def _on_add_app(self, group_id: str) -> None:
        """«+ Приложение»: из запущенных или файл exe (на Windows)."""
        self._win.menu([
            Item(T.rule_dialog.running, lambda: self._on_pick_running(group_id), "apps"),
            winapi.IS_WINDOWS and Item(T.rule_dialog.browse, lambda: self._on_browse_exe(group_id), "plus"),
        ])

    def _on_pick_running(self, group_id: str) -> None:
        self._win.dialogs.pick_app(lambda exe: self._on_app_picked(group_id, exe))

    def _on_browse_exe(self, group_id: str) -> None:
        self._win.pick_file(T.groups.add_app, [(T.rule_dialog.exe_files, "*.exe"), (T.settings.all_files, "*.*")],
                            lambda path: self._on_app_picked(group_id, PureWindowsPath(path).name))

    def _on_app_picked(self, group_id: str, exe: str) -> None:
        """Правило у приложения уже было — тост «exe: было → автогруппа»."""
        ctrl = self._win.ctrl
        old = ctrl.app_rule(exe)
        before = rule_target(ctrl, old)["target"] if old else ""
        if (rule := ctrl.add_app(group_id, exe)) and old:
            new = rule_target(ctrl, rule)["target"]
            self._win.toast(plain(T.groups.app_moved.format(app=exe, old=before, new=new)), GREEN)

    def _on_open_rules(self) -> None:
        self._win.show_rules("")
