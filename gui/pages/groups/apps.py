"""Приложения групп: меню приложения, перенос (меню, перетаскивание чипа, режим выбора), «+» (окно нового правила
с действием «группа»), «Убрать правило». Каждый перенос — тост с «Вернуть»."""
from __future__ import annotations

from typing import TYPE_CHECKING

from app.actions.apps import MoveChange
from app.state.models import GROUP, OTHERS, Group, Rule
from common.parser.models import Server
from engine.routing.plan import BLOCK, DIRECT
from gui.kit.menu import Item, MenuHead, MenuItem
from gui.rows import new_group_item
from common.texts import T
from gui.kit.theme import fmt_speed
from gui.present import action_name, apps_text, exe_name, group_title, rule_speeds, rule_title
from .shared import address, group_items, rule_picks, set_rule_enabled, undo_move, warn_group_off

if TYPE_CHECKING:
    from gui.window import MainWindow

_SEARCH_FROM = 7  # групп в меню «Переместить в группу», с которых над ними поле поиска


def _head_name(r: Rule) -> tuple[str, tuple[str, ...]]:
    """Имя шапки меню и метки после него: у правила нескольких exe — имя правила (без имени — первый exe) и
    остальные exe."""
    exes = tuple(exe_name(p) for p in r.processes)
    if len(exes) < 2:
        return rule_title(r), ()
    return (r.name, exes) if r.name else (exes[0], exes[1:])


def _dragged(rule_id: str, exe: str) -> dict[str, list[str]]:
    """Перетаскиваемое для Apps.move_apps: exe — чип одного exe правила нескольких, "" — правило целиком."""
    return {rule_id: [exe] if exe else []}


class Apps:
    def __init__(self, win: MainWindow) -> None:
        self._win = win
        self._picked: set[tuple[str, str]] | None = None  # режим выбора: отметки (rule_picks); None — выключен
        win.bind(win.ui.Groups, app_menu=self._on_app_menu, add_app=self.on_add, drop=self._on_drop,
                 drop_new=self._on_drop_new, pick_app=self._on_pick_app, select_cancel=self._on_select_cancel,
                 select_move=self._on_select_move)

    def picked(self, groups: list[Group]) -> set[tuple[str, str]] | None:
        """Отметки режима выбора: приложения, ушедшие из групп, снимаются, без групп режим выключается."""
        if self._picked is not None:
            rules = self._win.ctrl.store.rules
            present = {x for g in groups for r in rules.apps_in(g) for x in rule_picks(r)}
            self._picked = present & self._picked if groups else None
        return self._picked

    def on_add(self, group_id: str) -> None:
        """«+» и «Добавить приложения…»: окно нового правила с действием «эта группа»."""
        if self._win.ctrl.store.groups.get(group_id):
            self._win.close_menu()
            self._win.dialogs.rule(self._on_rule_save, Rule(action=GROUP, group_id=group_id), new=True)

    def _move_item(self, apps: dict[str, list[str]], skip: str) -> Item:
        """«Переместить в группу ▸»: группы, кроме skip (от _SEARCH_FROM — с поиском), в конце — «Новая группа…»
        (панель серверов). apps — {id правила: переносимые exe}, без exe — правило целиком (Apps.move_apps)."""
        many = sum(g.id != skip for g in self._win.ctrl.store.groups) >= _SEARCH_FROM
        return Item(T.groups.to_group, self._group_items(apps, skip), "grid",
                    search=(lambda q: self._on_group_search(apps, skip, q)) if many else None)

    def _group_items(self, apps: dict[str, list[str]], skip: str, query: str = "") -> list[MenuItem]:
        """Группы под query; «Новая группа…» поиском не скрывается."""
        return [*group_items(self._win.ctrl, skip, lambda g: self._on_move(apps, g.id), query), "-",
                new_group_item(lambda: self._on_move_panel(apps), panel=False)]

    def _app_items(self, group_id: str, rule_id: str) -> list[MenuItem]:
        """Меню приложения: «Изменить правило…», включение правила, перенос, выбор нескольких. «Все остальные» не
        правятся и не выключаются: вместо этого «Напрямую» и «Блокировать»."""
        many = Item(T.groups.select_many, lambda: self._on_select_start(group_id, rule_id), "select")
        if rule_id == OTHERS:
            return [
                self._move_item({rule_id: []}, group_id),
                Item(action_name(DIRECT), lambda: self._on_others(DIRECT), "go"),
                Item(action_name(BLOCK), lambda: self._on_others(BLOCK), "block"),
                "-",
                many,
            ]
        r = self._win.ctrl.store.rules.get(rule_id)
        on = bool(r and r.enabled)
        return [
            Item(T.groups.app_rule_edit, lambda: self._on_rule_edit(rule_id), "pencil"),
            Item(T.groups.app_off if on else T.groups.app_on, lambda: self._on_rule_enable(rule_id, not on), "power"),
            "-",
            self._move_item({rule_id: []}, group_id),
            "-",
            many,
        ]

    def _on_rule_enable(self, rule_id: str, on: bool) -> None:
        set_rule_enabled(self._win, rule_id, on)

    def _moved(self, change: MoveChange, target: Group | str | None) -> None:
        """Тост переноса в target (группа или название действия): «exe → цель», с удалённым источником, «Перенесено
        N приложений → цель» (несколько правил). Режим выбора завершается."""
        store = self._win.ctrl.store
        self._picked = None
        name = group_title(target) if isinstance(target, Group) else target or ""
        rules = [r for rule_id, *_ in change.targets if (r := store.rules.get(rule_id))]
        what = rule_title(rules[0]) if rules else ""
        gone = [group_title(old) for _, old in change.groups if not store.groups.get(old.id)]
        if len(rules) > 1:
            text = T.groups.moved_n.format(apps=apps_text(sum(len(rule_picks(r)) for r in rules)), target=name)
        elif gone:
            text = T.groups.moved_gone.format(what=what, target=name, source=gone[0])
        else:
            text = T.groups.moved.format(what=what, target=name)
        undo_move(self._win, text, change)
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
        traffic = T.units.received.format(size=fmt_speed(speed)) if speed is not None else T.groups.no_traffic
        name, tags = _head_name(r)
        head = MenuHead(name, "", "", " · ".join(x for x in (group_title(g), address(g), traffic) if x),
                        None if rule_id == OTHERS else lambda: self._on_app_remove(rule_id), T.groups.app_remove,
                        tags, lambda: self._on_rule_edit(rule_id), T.groups.app_rule_edit)
        self._win.menu(self._app_items(group_id, rule_id), head=head)

    def _on_group_search(self, apps: dict[str, list[str]], skip: str, query: str) -> list[MenuItem]:
        return self._group_items(apps, skip, query)

    def _on_move_panel(self, apps: dict[str, list[str]]) -> None:
        """«Новая группа…»: панель серверов, приложения — в группу выбранного сервера (Apps.move_to_server)."""
        self._win.dialogs.server(lambda s: self._on_move_server(apps, s))

    def _on_move_server(self, apps: dict[str, list[str]], server: Server) -> None:
        ctrl = self._win.ctrl
        change = ctrl.apps.move_to_server(apps, server)
        if change and (r := ctrl.store.rules.get(change.targets[0][0])):
            self._moved(change, ctrl.store.groups.get(r.group_id))

    def _on_move(self, apps: dict[str, list[str]], group_id: str) -> None:
        ctrl = self._win.ctrl
        if change := ctrl.apps.move_apps(apps, group_id):
            self._moved(change, ctrl.store.groups.get(group_id))

    def _on_others(self, action: str) -> None:
        if change := self._win.ctrl.apps.move_others(action):
            self._moved(change, action_name(action))

    def _on_drop(self, rule_id: str, exe: str, group_id: str) -> None:
        """Бросок чипа: вне группы и на свою — ничего; exe — чип exe раскрытой группы: переносится только он."""
        ctrl = self._win.ctrl
        r = ctrl.store.rules.get(rule_id)
        moving = group_id and r and r.group_id != group_id
        change = ctrl.apps.move_apps(_dragged(rule_id, exe), group_id) if moving else None
        if change:
            self._moved(change, ctrl.store.groups.get(group_id))
        else:
            self._win.groups.refresh()  # строки не обновлялись, пока тянули

    def _on_drop_new(self, rule_id: str, exe: str) -> None:
        """Бросок на пустое место: выбор сервера, приложение — в группу только этого сервера (новую, если её нет)."""
        self._win.groups.refresh()
        if self._win.ctrl.store.rules.get(rule_id):
            self._win.dialogs.server(lambda s: self._on_move_server(_dragged(rule_id, exe), s))

    # --- обработчики: режим выбора ---

    def _on_select_start(self, group_id: str, rule_id: str) -> None:
        """Все группы раскрыты, у приложений флажки; приложения этого правила уже отмечены, его группа
        становится выбранной."""
        win = self._win
        if win.ctrl.store.groups.get(group_id):
            win.ctrl.groups.select(group_id)
        r = win.ctrl.store.rules.get(rule_id)
        self._picked = rule_picks(r) if r else set()
        win.servers.refresh_groups()
        win.groups.refresh()

    def _on_pick_app(self, rule_id: str, exe: str) -> None:
        """Отметка чипа: exe — только он; "" (подложка, чип правила одного exe) — правило целиком: отмечено не
        всё — отмечается всё, иначе снимается."""
        r = self._win.ctrl.store.rules.get(rule_id)
        if self._picked is None or not r:
            return
        marks = {(rule_id, exe)} if exe else rule_picks(r)
        self._picked = self._picked - marks if marks <= self._picked else self._picked | marks
        self._win.groups.refresh()

    def _on_select_cancel(self) -> None:
        self._picked = None
        self._win.groups.refresh()

    def _on_select_move(self) -> None:
        """«Перенести в ▾»: «Переместить в группу ▸» (все); приложения, уже стоящие в цели, пропускаются."""
        if not self._picked:
            return
        rules = self._win.ctrl.store.rules
        apps = {r.id: [p for p in r.processes if (r.id, p) in self._picked]
                for r in [*rules, rules.others] if rule_picks(r) & self._picked}
        self._win.menu([self._move_item(apps, "")])

    # --- обработчики: добавление и удаление ---

    def _on_rule_edit(self, rule_id: str) -> None:
        if r := self._win.ctrl.store.rules.get(rule_id):
            self._win.dialogs.rule(self._on_rule_save, r)

    def _on_rule_save(self, rule: Rule) -> None:
        self._win.ctrl.rules.save(rule)
        warn_group_off(self._win, rule.id)

    def _on_app_remove(self, rule_id: str) -> None:
        """Без подтверждения: тост с «Вернуть»."""
        r = self._win.ctrl.store.rules.get(rule_id)
        if r and (change := self._win.ctrl.apps.remove_app(rule_id)):
            undo_move(self._win, T.groups.app_removed.format(app=rule_title(r)), change)
