"""Приложения групп: меню приложения, перенос (меню, перетаскивание чипа, режим выбора), «+» (окно нового правила
с действием «группа»), «Убрать правило». Каждый перенос — тост с «Вернуть»."""
from __future__ import annotations

from typing import TYPE_CHECKING

from app.actions.autos import AutoChange
from app.state.models import GROUP, OTHERS, Group, Rule
from common.parser.models import Server
from gui.kit.menu import Item, MenuHead, MenuItem
from common.texts import T
from gui.kit.theme import fmt_speed
from gui.present import apps_text, exe_name, group_title, rule_speeds, rule_title
from .shared import address, group_items, undo_auto

if TYPE_CHECKING:
    from gui.window import MainWindow

_SEARCH_FROM = 7  # групп в меню «Переместить в группу» и «Добавить в группу», с которых над ними поле поиска


def _head_name(r: Rule) -> tuple[str, tuple[str, ...]]:
    """Имя шапки меню и метки после него: у правила нескольких exe — имя правила (без имени — первый exe) и
    остальные exe."""
    exes = tuple(exe_name(p) for p in r.processes)
    if len(exes) < 2:
        return rule_title(r), ()
    return (r.name, exes) if r.name else (exes[0], exes[1:])


class Apps:
    def __init__(self, win: MainWindow) -> None:
        self._win = win
        self._picked: set[str] | None = None  # режим выбора: id отмеченных правил; None — режим выключен
        win.bind(win.ui.Groups, app_menu=self._on_app_menu, add_app=self._on_add_app, drop=self._on_drop, drop_new=self._on_drop_new, pick_app=self._on_pick_app,
                 select_cancel=self._on_select_cancel, select_move=self._on_select_move)

    def picked(self, groups: list[Group]) -> set[str] | None:
        """Отмеченные в режиме выбора: правила, ушедшие из групп, снимаются, без групп режим выключается."""
        if self._picked is not None:
            store = self._win.ctrl.store
            self._picked = {r.id for g in groups for r in store.rules.of(g)} & self._picked if groups else None
        return self._picked

    def add(self, group_id: str, processes: tuple[str, ...] = ()) -> None:
        """«+», «Добавить приложения…» и «Добавить в группу» чипа: окно нового правила с действием «эта группа»,
        processes — уже вписанные exe."""
        if self._win.ctrl.store.groups.get(group_id):
            self._win.close_menu()
            self._win.dialogs.rule(self._on_apps_save, Rule(processes=list(processes), action=GROUP,
                                                            group_id=group_id), new=True, apps=True)

    def stop(self) -> None:
        """Режим выбора выключен; перерисовку делает вызывающий."""
        self._picked = None

    def _move_items(self, rule_ids: list[str], skip: str) -> list[MenuItem]:
        """Куда перенести приложения: «В группу ▸» (кроме skip; от _SEARCH_FROM — с поиском), «Другой сервер… ▸»."""
        ctrl = self._win.ctrl
        many = sum(g.id != skip for g in ctrl.store.groups) >= _SEARCH_FROM
        return [
            Item(T.groups.to_group, self._group_items(rule_ids, skip), "grid",
                 search=(lambda q: self._on_group_search(rule_ids, skip, q)) if many else None),
            Item(T.groups.other_server, lambda: self._on_move_panel(rule_ids, skip), "swap", panel=True),
        ]

    def _group_items(self, rule_ids: list[str], skip: str, query: str = "") -> list[MenuItem]:
        return group_items(self._win.ctrl, skip, lambda g: self._on_move(rule_ids, g.id), query)

    def _app_items(self, group_id: str, rule_id: str) -> list[MenuItem]:
        """Меню приложения: у правила нескольких exe — «Изменить правило…»; «Переместить в группу ▸», «Добавить в
        группу ▸» — окно нового правила выбранной группы с exe правила (как «+» группы), «Другой сервер… ▸»; выбор
        нескольких."""
        ctrl = self._win.ctrl
        r = ctrl.store.rules.get(rule_id)
        many = r is not None and len(r.processes) > 1
        search = sum(g.id != group_id for g in ctrl.store.groups) >= _SEARCH_FROM
        move, server = self._move_items([rule_id], group_id)
        return [
            many and Item(T.groups.app_rule_edit, lambda: self._on_rule_edit(rule_id), "pencil"),
            many and "-",
            move,
            bool(r and r.processes) and Item(
                T.groups.add_to_group, self._add_items(rule_id, group_id), "plus",
                search=(lambda q: self._on_add_search(rule_id, group_id, q)) if search else None),
            server,
            "-",
            Item(T.groups.select_many, lambda: self._on_select_start(group_id, rule_id), "select"),
        ]

    def _add_items(self, rule_id: str, skip: str, query: str = "") -> list[MenuItem]:
        return group_items(self._win.ctrl, skip, lambda g: self._on_add_to(rule_id, g.id), query)

    def _moved(self, change: AutoChange, target: Group | None) -> None:
        """Тост переноса: «exe → цель», с удалённым источником, «Перенесено N приложений → цель». Режим выбора
        завершается."""
        store = self._win.ctrl.store
        self._picked = None
        name = group_title(target) if target else ""
        apps = [rule_title(r) for rule_id, *_ in change.targets if (r := store.rules.get(rule_id))]
        gone = [group_title(old) for _, old in change.groups if not store.groups.get(old.id)]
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
        """Шапка: приложение, группа, порт и скорость, у правила нескольких exe — они метками после имени
        (не поместившиеся — «+N», открывает окно правила); «Убрать правило» — корзина (у «Все остальные» её нет)."""
        ctrl = self._win.ctrl
        store = ctrl.store
        if not (g := store.groups.get(group_id)) or not (r := store.rules.get(rule_id)):
            return
        speed = rule_speeds(ctrl).get(rule_id)
        traffic = T.groups.down.format(speed=fmt_speed(speed)) if speed is not None else T.groups.no_traffic
        name, tags = _head_name(r)
        head = MenuHead(name, "", "", " · ".join(x for x in (group_title(g), address(g), traffic) if x),
                        None if rule_id == OTHERS else lambda: self._on_app_remove(rule_id), T.groups.app_remove,
                        tags, lambda: self._on_rule_edit(rule_id), T.groups.app_rule_edit)
        self._win.menu(self._app_items(group_id, rule_id), head=head)

    def _on_group_search(self, rule_ids: list[str], skip: str, query: str) -> list[MenuItem]:
        return self._group_items(rule_ids, skip, query)

    def _on_move_panel(self, rule_ids: list[str], group_id: str) -> None:
        """«Другой сервер…»: из автогруппы — сначала быстрые, иначе — серверы по подпискам."""
        g = self._win.ctrl.store.groups.get(group_id)
        self._win.dialogs.auto_server(g if g and g.auto else None, lambda s: self._on_move_server(rule_ids, s), False)

    def _on_move_server(self, rule_ids: list[str], server: Server) -> None:
        ctrl = self._win.ctrl
        if change := ctrl.autos.move_to_server(rule_ids, server):
            self._moved(change, ctrl.store.auto_group(server))

    def _on_move(self, rule_ids: list[str], group_id: str) -> None:
        ctrl = self._win.ctrl
        if change := ctrl.autos.move_apps(rule_ids, group_id):
            self._moved(change, ctrl.store.groups.get(group_id))

    def _on_drop(self, rule_id: str, group_id: str) -> None:
        """Бросок чипа: вне группы и на свою — ничего."""
        r = self._win.ctrl.store.rules.get(rule_id)
        if group_id and r and r.group_id != group_id:
            self._on_move([rule_id], group_id)
        else:
            self._win.groups.refresh()  # строки не обновлялись, пока тянули

    def _on_drop_new(self, rule_id: str) -> None:
        """Бросок на пустое место: выбор сервера, приложение — в его автогруппу (новую, если её нет)."""
        self._win.groups.refresh()
        if self._win.ctrl.store.rules.get(rule_id):
            self._win.dialogs.auto_server(None, lambda s: self._on_move_server([rule_id], s), False)

    # --- обработчики: режим выбора ---

    def _on_select_start(self, group_id: str, rule_id: str) -> None:
        """Все группы раскрыты, у приложений флажки; это приложение уже отмечено, его группа становится выбранной."""
        win = self._win
        if (g := win.ctrl.store.groups.get(group_id)) and g.auto:
            win.groups.autos.select(group_id)
        elif g:
            win.groups.autos.deselect()
            win.ctrl.groups.select(group_id)
        self._picked = {rule_id}
        win.servers.refresh_groups()
        win.groups.refresh()

    def _on_pick_app(self, rule_id: str) -> None:
        if self._picked is not None:
            self._picked ^= {rule_id}
            self._win.groups.refresh()

    def _on_select_cancel(self) -> None:
        self._picked = None
        self._win.groups.refresh()

    def _on_select_move(self) -> None:
        """«Перенести в ▾»: «В группу ▸» (все), «Другой сервер… ▸»; приложения, уже стоящие в цели, пропускаются."""
        if not self._picked:
            return
        rules = self._win.ctrl.store.rules
        ids = [r.id for r in [*rules, rules.others] if r.id in self._picked]
        self._win.menu(self._move_items(ids, ""))

    # --- обработчики: добавление и удаление ---

    def _on_add_search(self, rule_id: str, skip: str, query: str) -> list[MenuItem]:
        return self._add_items(rule_id, skip, query)

    def _on_add_to(self, rule_id: str, group_id: str) -> None:
        if r := self._win.ctrl.store.rules.get(rule_id):
            self.add(group_id, tuple(r.processes))

    def _on_rule_edit(self, rule_id: str) -> None:
        if r := self._win.ctrl.store.rules.get(rule_id):
            self._win.dialogs.rule(self._on_rule_save, r)

    def _on_rule_save(self, rule: Rule) -> None:
        self._win.ctrl.rules.save(rule)

    def _on_apps_save(self, rule: Rule) -> None:
        self._win.ctrl.rules.add_apps(rule)

    def _on_app_remove(self, rule_id: str) -> None:
        """Без подтверждения: тост с «Вернуть»."""
        r = self._win.ctrl.store.rules.get(rule_id)
        if r and (change := self._win.ctrl.autos.remove_app(rule_id)):
            undo_auto(self._win, T.groups.app_removed.format(app=rule_title(r)), change)

    def _on_add_app(self, group_id: str) -> None:
        self.add(group_id)
