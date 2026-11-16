"""Исполняемые файлы ядер: поиск, проверка версии."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

from common.texts import T
from .singbox.program import SingBox
from .xray.program import Xray

_DIR = Path(sys.argv[0]).resolve().parent  # каталог run.pyw или собранного exe


def exe_name(name: str) -> str:
    return f"{name}.exe" if sys.platform == "win32" else name


def find_exe(name: str, near: str = "") -> str:
    """name без .exe: рядом с near (путь к другому exe), рядом с run.pyw, в core\\ (свои ядра пользователя),
    в bin\\<name>\\ (ядра из сборки, deploy/fetch_cores.py), в PATH."""
    exe = exe_name(name)
    dirs = ([Path(near).parent] if near else []) + [_DIR, _DIR / "core", _DIR / "bin" / name]
    for d in dirs:
        if (d / exe).is_file():
            return str(d / exe)
    return shutil.which(exe) or ""


def missing(path: str, name: str = "xray") -> str:
    """Что не так с путём к name.exe, без запуска; пусто — файл есть."""
    return "" if path and Path(path).is_file() else T.process.exe_missing.format(name=name)


def _check(path: str, name: str, runtime: type[Xray] | type[SingBox]) -> tuple[bool, str]:
    if msg := missing(path, name):
        return False, msg
    try:
        return True, runtime(path).version()
    except RuntimeError as e:
        return False, str(e)


def check_xray(path: str) -> tuple[bool, str]:
    """(True, версия) или (False, что не так)."""
    return _check(path, "xray", Xray)


def check_singbox(path: str) -> tuple[bool, str]:
    return _check(path, "sing-box", SingBox)
