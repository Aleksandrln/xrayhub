"""Процессы для выбора приложения (меню группы «Добавить приложения», «Запущенные» в правилах): строка — значок или
буква, имя exe, справа группа, к которой приложение привязано."""
from __future__ import annotations

import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PureWindowsPath

import slint

from app.state.store import Store
from common import processes, winapi
from gui.kit.menu import App
from gui.kit.theme import app_hue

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


def snapshot(store: Store) -> list[Proc]:
    """Запущенные и привязанные к группам (не запущенные — с путём из Store.apps): сначала запущенные, затем
    по имени."""
    running = _running()
    procs = []
    for exe in running.keys() | {exe for exe in store.apps if store.rules.bound(exe)}:
        path = running.get(exe) or store.apps.get(exe, "")
        procs.append(Proc(exe, path, *_exe_info(path), exe in running))
    return sorted(procs, key=lambda p: (not p.running, p.exe))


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
