"""Исполняемые файлы ядер: поиск, проверка версии, запуск посредника sing-box."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

from common import winapi
from .singbox import SingBox
from .xray import Xray


def exe_name(name: str) -> str:
    return f"{name}.exe" if sys.platform == "win32" else name


def find_exe(name: str, near: str = "") -> str:
    """name без .exe: рядом с near (путь к другому exe), рядом с run.pyw, в core\\, в PATH."""
    exe = exe_name(name)
    here = Path(sys.argv[0]).resolve().parent
    dirs = ([Path(near).parent] if near else []) + [here, here / "core"]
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
    exe = Path(sys.executable)
    if (pythonw := exe.with_name("pythonw.exe")).is_file():
        exe = pythonw
    return winapi.run_as_admin(str(exe), [str(Path(sys.argv[0]).resolve()), *args])
