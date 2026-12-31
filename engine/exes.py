"""Исполняемые файлы ядер: поиск, проверка версии."""
from __future__ import annotations

import re
import shutil
import sys
import tomllib
from pathlib import Path
from typing import NamedTuple

from common import paths
from common.texts import T
from .singbox.program import SingBox
from .xray.config import min_version
from .xray.program import Xray

XRAY, ROUTER = "xray", "sb-router"   # имена ядер: exe без .exe, каталоги bin\<имя>\; xray — и раздел cores.toml
_DIR = Path(sys.argv[0]).resolve().parent  # каталог run.pyw или собранного exe
_CORES = paths.CONFIG / "cores.toml"  # версии ядер сборки (deploy/fetch_cores.py) — проверенные
_NUMBER = re.compile(r"\d+(?:\.\d+)+")


class XrayPick(NamedTuple):
    exe: str      # какой запускать: из настроек или встроенный
    version: str  # его номер; пусто — не найден, не запускается или слишком старый
    note: str     # что не так с xray из настроек; пусто — всё в порядке


def exe_name(name: str) -> str:
    return f"{name}.exe" if sys.platform == "win32" else name


def find_exe(name: str) -> str:
    """name без .exe: рядом с run.pyw, в bin\\<name>\\ (ядра сборки),
    в core\\ и router\\build\\ (ядра при запуске из исходников), в PATH."""
    exe = exe_name(name)
    for d in (_DIR, _DIR / "bin" / name, _DIR / "core", _DIR / "router" / "build"):
        if (d / exe).is_file():
            return str(d / exe)
    return shutil.which(exe) or ""


def missing(path: str) -> str:
    """Что не так с путём к xray, без запуска; пусто — файл есть."""
    return "" if path and Path(path).is_file() else T.xray.not_found


def router_missing(path: str) -> str:
    """То же для роутера: его ставит сама программа, в настройках пути к нему нет."""
    return "" if path and Path(path).is_file() else T.singbox.exe_missing.format(name=exe_name(ROUTER))


def _check(path: str, problem: str, runtime: type[Xray] | type[SingBox]) -> tuple[bool, str]:
    if problem:
        return False, problem
    try:
        return True, runtime(path).version()
    except RuntimeError as e:
        return False, str(e)


def check_router(path: str) -> tuple[bool, str]:
    """(True, строка с версией sing-box) или (False, что не так)."""
    return _check(path, router_missing(path), SingBox)


def number(version: str) -> str:
    """Номер из строки `version` ядра: «Xray 26.11.9 (Xray, …) …», «sb-router, sing-box v1.14.2»; нет — вся строка."""
    return m.group() if (m := _NUMBER.search(version)) else version


def _outdated(version: str) -> bool:
    """version (number) старее min_version. Номера нет (своя сборка) — решает сам xray при запуске."""
    if not _NUMBER.fullmatch(version):
        return False
    got, low = ([int(n) for n in v.split(".")] for v in (version, min_version()))
    return got < low


def _tested(name: str) -> str:
    """Версия name из cores.toml; пусто — файла нет."""
    try:
        return tomllib.loads(_CORES.read_text("utf-8"))[name]["version"]
    except (OSError, tomllib.TOMLDecodeError, KeyError):
        return ""


def _untested(version: str) -> str:
    """Предупреждение, если xray не той версии, что в cores.toml; пусто — та же или сравнивать не с чем."""
    want = _tested(XRAY)
    return T.process.untested.format(name=XRAY, got=version, version=want) if want and version != want else ""


def pick_xray(path: str) -> XrayPick:
    """Какой xray запускать: path из настроек, а если он старее min_version — встроенный. Запускает `version`."""
    ok, line = _check(path, missing(path), Xray)
    if not ok:
        return XrayPick(path, "", line)
    version = number(line)
    if not _outdated(version):
        return XrayPick(path, version, _untested(version))
    problem, own = T.xray.outdated.format(got=version, min=min_version()), find_exe(XRAY)
    ok, line = _check(own, missing(own), Xray)
    if ok and not _outdated(number(line)):
        return XrayPick(own, number(line), T.xray.fallback.format(problem=problem))
    return XrayPick(path, "", problem)
