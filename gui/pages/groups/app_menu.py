"""Вложенный список меню группы и автогруппы «Добавить приложения»: процессы по разделам — в этой группе, в других
группах, запущены без группы. Щелчок привязывает процесс к группе или отвязывает (правило), меню остаётся открытым."""
from __future__ import annotations

from typing import TYPE_CHECKING

from app.actions.autos import AutoChange
from app.state.models import Group
from app.state.rules import app_name
from common import winapi
from gui.kit.menu import App, Fold, Item, Label, MenuItem
from gui.kit.texts import T
from gui.present import group_title
from gui.procs import Proc, snapshot
from .shared import revert_auto, undo_auto

if TYPE_CHECKING:
    from gui.window import MainWindow

_SHOWN, _WHOLE = 3, 5  # раздел длиннее _WHOLE строк сворачивается до первых _SHOWN и «Ещё N»


class AppMenu:
    def __init__(self, win: MainWindow) -> None:
        self._win = win
        self._group_id = ""
        self._stale = True  # снимок процессов — при первом показе списка после open
        self._loading = 0   # номер снимка, который строится в фоне; 0 — снимок готов
        self._serial = 0
        self._procs: list[Proc] = []
        self._unfolded: set[str] = set()  # разделы, развёрнутые из «Ещё N»
        # На момент открытия: exe → id группы, к которой он привязан (по ним разделы, строки не перескакивают),
        # id группы → имя (группа могла удалиться: автогруппа без приложений).
        self._was: dict[str, str] = {}
        self._names: dict[str, str] = {}
        # Перенесённые сюда из другой группы: exe → отмена переноса (Autos.revert); None — exe был в общем правиле,
        # ему добавлено своё, отмена — убрать его.
        self._undo: dict[str, AutoChange | None] = {}

    def item(self, g: Group, hint: str) -> Item:
        """Пункт меню группы: список рядом с меню — запущенные процессы и привязанные к группам. Снимок процессов —
        при первом показе списка, до следующего открытия меню группы."""
        self._group_id, self._stale = g.id, True
        return Item(T.groups.menu_apps, [], "apps", hint, search=self._items,
                    heading=T.groups.apps_title.format(name=group_title(g)), placeholder=T.groups.apps_search)

    def _take_snapshot(self) -> None:
        """Пока снимок строится в фоне, в списке «загрузка»; готов — список перестраивается, если ещё открыт."""
        self._serial += 1
        self._loading, self._stale = self._serial, False
        snapshot(self._win, lambda procs, n=self._serial: self._on_snapshot(n, procs))

    def _on_snapshot(self, serial: int, procs: list[Proc]) -> None:
        if serial != self._loading:
            return
        store = self._win.ctrl.store
        self._procs, self._loading = procs, 0
        self._was = {p.exe: r.group_id for p in procs if (r := store.rules.bound(p.exe))}
        self._names = {x.id: group_title(x) for x in store.groups}
        self._undo, self._unfolded = {}, set()
        self._win.side.refresh(self._items)

    def _items(self, query: str) -> list[MenuItem]:
        """Разделы; длинный — первые строки и «Ещё N» (разворачивает остальные). При поиске всё видно."""
        if self._stale:
            self._take_snapshot()
        out: list[MenuItem] = [Label(T.groups.apps_loading)] if self._loading else self._sections_items(query)
        gid = self._group_id
        return out + [
            "-",
            winapi.IS_WINDOWS and Item(T.groups.apps_browse, lambda: self._on_browse(gid), "plus"),
            Item(T.groups.apps_rules, lambda: self._on_rules(gid), "rules"),
        ]

    def _sections_items(self, query: str) -> list[MenuItem]:
        q = query.strip()
        procs = [p for p in self._procs if p.fits(q)]
        out: list[MenuItem] = []
        for key, title, part in self._sections(procs):
            if not part:
                continue
            out.append(Label(T.groups.apps_section.format(title=title, n=len(part))))
            if q or len(part) <= _WHOLE:
                out += [self._app_row(p) for p in part]
                continue
            rest = part[_SHOWN:]
            marked = sum(self._bound(p.exe) == self._group_id for p in rest)
            folded = key not in self._unfolded
            out += [self._app_row(p) for p in part[:_SHOWN]]
            out.append(Fold(T.groups.apps_more.format(n=len(rest)), lambda key=key: self._on_fold(key),
                            T.groups.apps_marked.format(n=marked) if marked else "", folded))
            if not folded:
                out += [self._app_row(p) for p in rest]
        if not procs:
            out.append(Label(T.groups.apps_none))
        return out

    def _sections(self, procs: list[Proc]) -> list[tuple[str, str, list[Proc]]]:
        """(ключ, заголовок, процессы) по привязкам на момент открытия."""
        was, gid = self._was, self._group_id
        return [
            ("mine", T.groups.apps_mine, [p for p in procs if was.get(p.exe) == gid]),
            ("other", T.groups.apps_other, [p for p in procs if was.get(p.exe, gid) != gid]),
            ("free", T.groups.apps_free, [p for p in procs if p.exe not in was]),
        ]

    def _app_row(self, p: Proc) -> App:
        """Справа — группа, к которой процесс привязан сейчас, или «было: группа», если его перенесли сюда;
        перенесённый в этом меню — с кнопкой «Вернуть»."""
        now, before, gid = self._bound(p.exe), self._was.get(p.exe, ""), self._group_id
        hint = self._group_name(now) if now and now != gid else \
            T.groups.apps_was.format(name=self._group_name(before)) if before and before != gid else ""
        if now == gid and p.exe in self._undo:
            return p.row(lambda: self._on_toggle(p), True, hint, lambda: self._on_undo(p.exe),
                         T.groups.apps_undo.format(name=self._group_name(before)))
        return p.row(lambda: self._on_toggle(p), now == gid, hint)

    def _bound(self, exe: str) -> str:
        r = self._win.ctrl.store.rules.bound(exe)
        return r.group_id if r else ""

    def _group_name(self, group_id: str) -> str:
        g = self._win.ctrl.store.groups.get(group_id)
        return self._names.get(group_id) or (group_title(g) if g else "")

    # --- обработчики ---

    def _on_fold(self, key: str) -> None:
        self._unfolded ^= {key}

    def _on_toggle(self, p: Proc) -> None:
        """Процесс из другой группы переносится сюда без подтверждения, перенос можно вернуть (_on_undo).
        Последнее правило автогруппы — как «Убрать правило»: автогруппа удаляется, меню закрывается, тост
        с «Вернуть»."""
        ctrl, store = self._win.ctrl, self._win.ctrl.store
        if not (g := store.groups.get(self._group_id)):
            return
        r = store.rules.bound(p.exe)
        self._undo.pop(p.exe, None)
        if r and r.group_id != g.id:
            if r.single_app and (change := ctrl.autos.move_apps([r.id], g.id)):
                self._undo[p.exe] = change
            elif ctrl.rules.add_app(g.id, p.exe, p.path):
                self._undo[p.exe] = None
        elif not r:
            ctrl.rules.add_app(g.id, p.exe, p.path)
        elif g.auto and store.rules.apps_of(g.id) == [p.exe] and store.rules.of(g) == [r] \
                and (change := ctrl.autos.remove_app(r.id)):
            self._win.close_menu()
            undo_auto(self._win, T.groups.app_removed.format(app=p.exe), change)
        else:
            ctrl.rules.unbind_app(p.exe)

    def _on_undo(self, exe: str) -> None:
        """Приложение возвращается в прежнюю группу (удалённая переносом автогруппа — с прежним портом)."""
        if exe not in self._undo:
            return
        if change := self._undo.pop(exe):
            revert_auto(self._win, change)
        else:
            self._win.ctrl.rules.unbind_app(exe)

    def _on_rules(self, group_id: str) -> None:
        self._win.show_rules(group_id)

    def _on_browse(self, group_id: str) -> None:
        self._win.pick_file(T.groups.add_app, [(T.rule_dialog.exe_files, "*.exe")],
                            lambda path: self._on_file(group_id, path))

    def _on_file(self, group_id: str, path: str) -> None:
        self._win.ctrl.rules.add_app(group_id, app_name(path), path)

