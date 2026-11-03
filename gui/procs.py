"""Процессы для выбора приложения (меню группы «Добавить приложения», «Запущенные» в правилах): строка — значок или
буква, имя exe, справа группа, к которой приложение привязано."""
from __future__ import annotations

import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PureWindowsPath
from typing import TYPE_CHECKING

import slint

from common import processes, winapi
from gui.kit.menu import App
from gui.kit.theme import app_hue

if TYPE_CHECKING:
    from gui.window import MainWindow

type _ExeInfo = tuple[str, tuple[int, int, bytes] | None]  # winapi.exe_info: название и значок

_OWN = ("xray", "sing-box")  # свои ядра: в списке не показываются
_info: dict[str, tuple[str, slint.Image | None]] = {}  # путь exe → (название, значок): одна картинка на путь


@dataclass(frozen=True)
class Proc:
    exe: str  # имя в нижнем регистре
    path: str
    title: str  # название из свойств exe, "" — не прочиталось
    icon: slint.Image | None
    running: bool

    def fits(self, query: str) -> bool:
        q = query.strip().lower()
        return q in self.exe or q in self.title.lower()

    def row(self, action: Callable[[], None], checked: bool = False, hint: str = "",
            undo: Callable[[], None] | None = None, undo_hint: str = "") -> App:
        return App(self.exe, action, self.icon, (self.title or self.exe)[:1].upper(), app_hue(self.exe),
                   self.running, checked, hint, undo, undo_hint)


def _running() -> dict[str, str]:
    """Запущенные процессы: имя в нижнем регистре → путь. Без системных (путь не прочитать или он в каталоге
    Windows), своих ядер и самой программы."""
    system = os.environ.get("SystemRoot", r"C:\Windows").lower().rstrip("\\") + "\\"
    out: dict[str, str] = {}
    for name, path in processes.running():
        exe = name.lower()
        if not path or path.lower().startswith(system) or path == sys.executable \
                or PureWindowsPath(exe).stem in _OWN:
            continue
        out.setdefault(exe, path)
    return out


def _collect(bound: dict[str, str], known: set[str]) -> tuple[dict[str, str], dict[str, str], dict[str, _ExeInfo]]:
    """В фоне: (запущенные, привязанные, сведения exe, которых нет в known)."""
    running = _running()
    paths = {running.get(exe) or bound.get(exe, "") for exe in running.keys() | bound.keys()}
    return running, bound, {path: winapi.exe_info(path) for path in paths - known}


def _image(icon: tuple[int, int, bytes] | None) -> slint.Image | None:
    """Значок exe; None — не прочитался, вместо него буква на квадрате."""
    if not icon:
        return None
    w, h, px = icon
    return slint.Image.load_from_array(memoryview(px).cast("B", (h, w, 4)))


def _with_info(running: dict[str, str], bound: dict[str, str], found: dict[str, _ExeInfo]) -> list[Proc]:
    """В потоке интерфейса: картинки Slint создаются здесь."""
    for path, (title, icon) in found.items():
        _info.setdefault(path, (title, _image(icon)))
    procs = []
    for exe in running.keys() | bound.keys():
        path = running.get(exe) or bound.get(exe, "")
        procs.append(Proc(exe, path, *_info[path], exe in running))
    return sorted(procs, key=lambda p: (not p.running, p.exe))


def snapshot(win: MainWindow, done: Callable[[list[Proc]], None]) -> None:
    """Запущенные и привязанные к группам (не запущенные — с путём из Store.apps): сначала запущенные, затем
    по имени. Процессы и сведения о новых exe читаются в пуле окна, done(список) — в потоке интерфейса."""
    store = win.ctrl.store
    bound = {exe: path for exe, path in list(store.apps.items()) if store.rules.bound(exe)}
    known = set(_info)
    win.background(lambda: _collect(bound, known), lambda found: done(_with_info(*found)))
