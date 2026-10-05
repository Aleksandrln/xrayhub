"""Подменю группы «Добавить приложения»: процессы по разделам — в этой группе, запущены без группы, в других
группах, не запущены. Щелчок привязывает процесс к группе или отвязывает (правило), меню остаётся открытым."""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import PureWindowsPath
from typing import TYPE_CHECKING

import slint

from app.state.models import Group
from app.state.rules import app_name
from common import winapi
from gui.kit.menu import App, Item, Label, MenuItem
from gui.kit.texts import T
from gui.kit.theme import app_hue
from gui.present import group_title

if TYPE_CHECKING:
    from gui.window import MainWindow

_SHOWN, _WHOLE = 3, 5  # раздел длиннее _WHOLE строк сворачивается до первых _SHOWN и «Ещё N»
_OWN = ("xray", "sing-box")  # свои ядра: в списке не показываются
_info: dict[str, tuple[str, slint.Image | None]] = {}  # путь exe → (название, значок): одна картинка на путь


@dataclass(frozen=True)
class _Proc:
    exe: str  # имя в нижнем регистре
    path: str
    title: str  # название из свойств exe, "" — не прочиталось
    icon: slint.Image | None
    running: bool


class AppMenu:
    def __init__(self, win: MainWindow) -> None:
        self._win = win
        self._group_id = ""
        self._procs: list[_Proc] = []
        # На момент открытия: exe → id группы, к которой он привязан (по ним разделы, строки не перескакивают),
        # id группы → имя (группа могла удалиться: автогруппа без приложений).
        self._was: dict[str, str] = {}
        self._names: dict[str, str] = {}

    def open(self, g: Group) -> None:
        """Меню на месте меню группы. Запущенные процессы — снимок на момент открытия."""
        store = self._win.ctrl.store
        running = _running()
        procs = []
        for exe in running.keys() | store.apps.keys():
            path = running.get(exe) or store.apps.get(exe, "")
            procs.append(_Proc(exe, path, *_exe_info(path), exe in running))
        self._procs = sorted(procs, key=lambda p: (not p.running, p.exe))
        self._group_id = g.id
        self._was = {p.exe: r.group_id for p in self._procs if (r := store.rules.bound(p.exe))}
        self._names = {x.id: group_title(x) for x in store.groups}
        self._win.menu(self._items, T.groups.apps_title.format(name=group_title(g)), search=T.groups.apps_search)

    def _items(self, query: str) -> list[MenuItem]:
        """Разделы; длинный — первые строки и «Ещё N» (остальные — во вложенном списке). При поиске всё видно."""
        q = query.strip().lower()
        procs = [p for p in self._procs if _fits(p, q)]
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
            out += [self._app_row(p) for p in part[:_SHOWN]]
            out.append(Item(T.groups.apps_more.format(n=len(rest)), [self._app_row(p) for p in rest], "more",
                            T.groups.apps_marked.format(n=marked) if marked else "", dim=True,
                            search=lambda text, key=key: self._on_side_search(key, text),
                            heading=T.groups.apps_side.format(title=title, n=len(rest)),
                            placeholder=T.groups.apps_side_search))
        if not procs:
            out.append(Label(T.groups.apps_none))
        gid = self._group_id
        return out + [
            "-",
            winapi.IS_WINDOWS and Item(T.groups.apps_browse, lambda: self._on_browse(gid), "plus"),
            Item(T.groups.apps_rules, lambda: self._on_rules(gid), "rules"),
        ]

    def _sections(self, procs: list[_Proc]) -> list[tuple[str, str, list[_Proc]]]:
        """(ключ, заголовок, процессы) по привязкам на момент открытия."""
        was, gid = self._was, self._group_id
        return [
            ("mine", T.groups.apps_mine, [p for p in procs if was.get(p.exe) == gid]),
            ("free", T.groups.apps_free, [p for p in procs if p.exe not in was and p.running]),
            ("other", T.groups.apps_other, [p for p in procs if was.get(p.exe, gid) != gid]),
            ("idle", T.groups.apps_idle, [p for p in procs if p.exe not in was and not p.running]),
        ]

    def _app_row(self, p: _Proc) -> App:
        """Справа — группа, к которой процесс привязан сейчас, или «было: группа», если его перенесли сюда."""
        now, before, gid = self._bound(p.exe), self._was.get(p.exe, ""), self._group_id
        hint = self._group_name(now) if now and now != gid else \
            T.groups.apps_was.format(name=self._group_name(before)) if before and before != gid else ""
        return App(p.exe, lambda: self._on_toggle(p), p.icon, (p.title or p.exe)[:1].upper(), app_hue(p.exe),
                   p.running, now == gid, hint)

    def _bound(self, exe: str) -> str:
        r = self._win.ctrl.store.rules.bound(exe)
        return r.group_id if r else ""

    def _group_name(self, group_id: str) -> str:
        g = self._win.ctrl.store.groups.get(group_id)
        return self._names.get(group_id) or (group_title(g) if g else "")

    # --- обработчики ---

    def _on_side_search(self, key: str, query: str) -> list[MenuItem]:
        """Скрытые за «Ещё N» процессы раздела key, подходящие под query."""
        part = next(part for k, _, part in self._sections(self._procs) if k == key)
        q = query.strip().lower()
        return [self._app_row(p) for p in part[_SHOWN:] if _fits(p, q)]

    def _on_toggle(self, p: _Proc) -> None:
        """Процесс из другой группы переносится сюда без подтверждения."""
        ctrl = self._win.ctrl
        if not ctrl.store.groups.get(self._group_id):
            return
        if self._bound(p.exe) == self._group_id:
            ctrl.rules.unbind_app(p.exe)
        else:
            ctrl.rules.add_app(self._group_id, p.exe, p.path)

    def _on_rules(self, group_id: str) -> None:
        self._win.show_rules(group_id)

    def _on_browse(self, group_id: str) -> None:
        self._win.pick_file(T.groups.add_app, [(T.rule_dialog.exe_files, "*.exe")],
                            lambda path: self._on_file(group_id, path))

    def _on_file(self, group_id: str, path: str) -> None:
        self._win.ctrl.rules.add_app(group_id, app_name(path), path)


def _fits(p: _Proc, q: str) -> bool:
    return q in p.exe or q in p.title.lower()


def _running() -> dict[str, str]:
    """Запущенные процессы: имя в нижнем регистре → путь. Без системных (путь не прочитать или он в каталоге
    Windows), своих ядер и самой программы."""
    system = os.environ.get("SystemRoot", r"C:\Windows").lower().rstrip("\\") + "\\"
    out: dict[str, str] = {}
    for name, path in winapi.processes():
        exe = name.lower()
        if not path or path.lower().startswith(system) or path == sys.executable \
                or PureWindowsPath(exe).stem in _OWN:
            continue
        out.setdefault(exe, path)
    return out


def _exe_info(path: str) -> tuple[str, slint.Image | None]:
    """Название и значок из ресурсов exe; не прочитались — "" и None (буква на квадрате)."""
    if path not in _info:
        title, icon = winapi.exe_info(path)
        image = None
        if icon:
            w, h, px = icon
            image = slint.Image.load_from_array(memoryview(px).cast("B", (h, w, 4)))
        _info[path] = title, image
    return _info[path]
