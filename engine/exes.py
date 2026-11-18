"""Исполняемые файлы ядер: поиск, проверка версии."""
from __future__ import annotations

import re
import shutil
import sys
import tomllib
from pathlib import Path

from common import paths
from common.texts import T
from .singbox.program import SingBox
from .xray.program import Xray

XRAY, SINGBOX = "xray", "sing-box"   # имена ядер: exe без .exe, каталоги bin\<имя>\, разделы cores.toml
_DIR = Path(sys.argv[0]).resolve().parent  # каталог run.pyw или собранного exe
_CORES = paths.CONFIG / "cores.toml"  # версии ядер сборки (deploy/fetch_cores.py) — проверенные
_NUMBER = re.compile(r"\d+(?:\.\d+)+")


def exe_name(name: str) -> str:
    return f"{name}.exe" if sys.platform == "win32" else name


def find_exe(name: str, near: str = "") -> str:
    """name без .exe: рядом с near (путь к другому exe), рядом с run.pyw, в bin\\<name>\\ (ядра сборки),
    в core\\ (ядра при запуске из исходников), в PATH."""
    exe = exe_name(name)
    dirs = ([Path(near).parent] if near else []) + [_DIR, _DIR / "bin" / name, _DIR / "core"]
    for d in dirs:
        if (d / exe).is_file():
            return str(d / exe)
    return shutil.which(exe) or ""


def missing(path: str, name: str = XRAY) -> str:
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
    return _check(path, XRAY, Xray)


def check_singbox(path: str) -> tuple[bool, str]:
    return _check(path, SINGBOX, SingBox)


def _tested(name: str) -> str:
    """Версия name из cores.toml; пусто — файла нет."""
    try:
        return tomllib.loads(_CORES.read_text("utf-8"))[name]["version"]
    except (OSError, tomllib.TOMLDecodeError, KeyError):
        return ""


def number(version: str) -> str:
    """Номер из строки `version` ядра: «Xray 26.11.9 (Xray, …) …», «sing-box version 1.14.2»; нет — вся строка."""
    return m.group() if (m := _NUMBER.search(version)) else version


def untested(name: str, version: str) -> str:
    """Предупреждение, если версия ядра (строка `version`) не из cores.toml; пусто — та же или сравнивать не с чем."""
    want, got = _tested(name), number(version)
    return T.process.untested.format(name=name, got=got, version=want) if want and got != want else ""
