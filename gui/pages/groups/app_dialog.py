"""Диалог «Приложения · группа» (карточка «+», меню группы «Добавить приложения»): процессы по разделам — в этой
группе, в других группах, запущены без группы; поле поиска добавляет и введённое имя exe. Щелчок привязывает процесс
к группе или отвязывает (правило), диалог остаётся открытым."""
from __future__ import annotations

from pathlib import PureWindowsPath
from typing import TYPE_CHECKING

from app.actions.autos import AutoChange
from app.state.rules import app_name
from common import winapi
from gui.kit.menu import Fold, Item, ItemList, Label, MenuItem
from common.texts import T
from gui.present import group_title, rule_title
from gui.procs import Proc, snapshot
from .shared import bind_app, revert_auto, undo_auto

if TYPE_CHECKING:
    from gui.window import MainWindow

_SHOWN, _WHOLE = 3, 5  # раздел длиннее _WHOLE строк сворачивается до первых _SHOWN и «Ещё N»
_KIND = "apps"  # Dialogs.open


def _typed_exe(text: str) -> str:
    """Имя exe из введённого текста (имя или путь, в кавычках или без); на Windows без расширения — с «.exe».
    "" — не имя файла."""
    name = app_name(text.strip().strip('"').strip())
    if not name or name in (".", "..") or any(c in name for c in '<>:"/|?*'):
        return ""
    return f"{name}.exe" if winapi.IS_WINDOWS and not PureWindowsPath(name).suffix else name


class AppDialog:
    def __init__(self, win: MainWindow) -> None:
        self._win = win
        self._g = win.ui.Dialogs
        self._list = ItemList(self._g, "apps_")
        self._group_id = ""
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
        win.bind(self._g, apps_picked=self._on_picked, apps_searched=self._list.on_search,
                 apps_accepted=self._on_accepted, apps_browse=self._on_browse, apps_rules=self._on_rules)

    def open(self, group_id: str) -> None:
        """Снимок процессов строится в фоне, пока — «Загрузка списка приложений…»."""
        if not (g := self._win.ctrl.store.groups.get(group_id)):
            return
        self._win.close_menu()
        self._group_id, self._procs = g.id, []
        self._serial += 1
        self._loading = self._serial
        snapshot(self._win, lambda procs, n=self._serial: self._on_snapshot(n, procs))
        self._list.show(self._items)
        self._win.dialogs.open(_KIND, T.groups.apps_title.format(name=group_title(g)), "", self._win.dialogs.close)

    def _shown(self) -> bool:
        return self._win.dialogs.showing() == _KIND

    def _on_snapshot(self, serial: int, procs: list[Proc]) -> None:
        if serial != self._loading:
            return
        store = self._win.ctrl.store
        self._procs, self._loading = procs, 0
        self._was = {p.exe: r.group_id for p in procs if (r := store.rules.bound(p.exe))}
        self._names = {x.id: group_title(x) for x in store.groups}
        self._undo, self._unfolded = {}, set()
        if self._shown():
            self._list.refresh()

    def _items(self, query: str) -> list[MenuItem]:
        """Введённое имя, которого нет в списке, — первой строкой «Добавить «имя»»; затем разделы, длинный —
        первые строки и «Ещё N» (разворачивает остальные). При поиске всё видно."""
        if self._loading:
            return [Label(T.groups.apps_loading)]
        exe = _typed_exe(query)
        new = exe and not any(p.exe == exe for p in self._procs)
        return [new and Item(T.groups.apps_typed.format(exe=exe), lambda: self._on_add_typed(exe), "plus", keep=True),
                *self._sections_items(query, bool(new))]

    def _sections_items(self, query: str, typed: bool) -> list[MenuItem]:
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
        if not procs and not typed:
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

    def _app_row(self, p: Proc) -> MenuItem:
        """Справа — группа, к которой процесс привязан сейчас, или «было: группа», если его перенесли сюда, или
        правило нескольких exe этой группы; перенесённый в этом диалоге — с кнопкой «Вернуть»."""
        r = self._win.ctrl.store.rules.bound(p.exe)
        now, before, gid = r.group_id if r else "", self._was.get(p.exe, ""), self._group_id
        hint = self._group_name(now) if now and now != gid else \
            T.groups.apps_was.format(name=self._group_name(before)) if before and before != gid else \
            T.groups.apps_in_rule.format(name=rule_title(r)) if r and len(r.processes) > 1 else ""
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

    def _on_picked(self, key: str) -> None:
        """Список перестраивается после действия: галочки, подписи справа, «Ещё N»."""
        if (item := self._list.item(key)) and callable(item.action):
            item.action()
            if self._shown():
                self._list.refresh()

    def _on_add_typed(self, exe: str) -> None:
        """Введённое имя — в группу; поиск сбрасывается."""
        if not self._win.ctrl.store.groups.get(self._group_id):
            return
        bind_app(self._win, self._group_id, exe)
        self._added(exe, self._win.ctrl.store.apps.get(exe, ""))
        self._g.apps_query = ""

    def _added(self, exe: str, path: str) -> None:
        """Добавленного не из списка — первым в разделе «В этой группе»: не прячется под «Ещё N»."""
        if not any(p.exe == exe for p in self._procs):
            self._procs.insert(0, Proc(exe, path, "", None, False))
            self._was[exe] = self._group_id

    def _on_accepted(self, text: str) -> None:
        """Enter в поле поиска: введённое имя, которого нет в списке, добавляется."""
        exe = _typed_exe(text)
        if exe and not self._loading and not any(p.exe == exe for p in self._procs):
            self._on_add_typed(exe)
            self._list.refresh()

    def _on_fold(self, key: str) -> None:
        self._unfolded ^= {key}

    def _on_toggle(self, p: Proc) -> None:
        """Процесс из другой группы переносится сюда без подтверждения, перенос можно вернуть (_on_undo).
        Последнее правило автогруппы — как «Убрать правило»: автогруппа удаляется, диалог закрывается, тост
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
            self._win.dialogs.close()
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

    def _on_rules(self) -> None:
        self._win.dialogs.close()
        self._win.show_rules(self._group_id)

    def _on_browse(self) -> None:
        self._win.pick_exe(T.groups.add_app, lambda path, gid=self._group_id: self._on_file(gid, path))

    def _on_file(self, group_id: str, path: str) -> None:
        """Выбранный файл — в группу; диалог ещё открыт для неё — файл в разделе «В этой группе»."""
        exe = app_name(path)
        bind_app(self._win, group_id, exe, path)
        if self._shown() and group_id == self._group_id and not self._loading:
            self._added(exe, path)
            self._list.refresh()
