"""Исполняемые файлы ядер: поиск, проверка версии, запуск посредника sing-box."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

from common import winapi
from .singbox import SingBox
from .xray import Xray

_PROGRAM = Path(sys.argv[0]).resolve()  # run.pyw или собранный exe
_DIR = _PROGRAM.parent
# Интерпретатор посредника: pythonw — без консоли.
_PYTHONW = Path(sys.executable).with_name("pythonw.exe")
_PYTHON = str(_PYTHONW) if _PYTHONW.is_file() else sys.executable


def exe_name(name: str) -> str:
    return f"{name}.exe" if sys.platform == "win32" else name


def find_exe(name: str, near: str = "") -> str:
    """name без .exe: рядом с near (путь к другому exe), рядом с run.pyw, в core\\, в PATH."""
    exe = exe_name(name)
    dirs = ([Path(near).parent] if near else []) + [_DIR, _DIR / "core"]
    for d in dirs:
        if (d / exe).is_file():
            return str(d / exe)
    return shutil.which(exe) or ""


def check_xray(path: str) -> tuple[bool, str]:
    """(True, версия) или (False, что не так)."""
    return _check(path, "xray", Xray)


def check_singbox(path: str) -> tuple[bool, str]:
    return _check(path, "sing-box", SingBox)


def _check(path: str, name: str, runtime: type[Xray] | type[SingBox]) -> tuple[bool, str]:
    if not path or not Path(path).is_file():
        return False, f"Не найден {name}.exe — укажите путь в настройках"
    try:
        return True, runtime(path).version()
    except RuntimeError as e:
        return False, str(e)


def spawn_helper(args: list[str]) -> bool:
    """Посредник sing-box — этот же run.pyw под pythonw (без консоли) или собранный exe, с правами администратора."""
    if getattr(sys, "frozen", False):  # PyInstaller: sys.executable — сам XrayHub.exe
        return winapi.run_as_admin(sys.executable, args)
    return winapi.run_as_admin(_PYTHON, [str(_PROGRAM), *args])
