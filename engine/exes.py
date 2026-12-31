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
from .xray.config import min_version
from .xray.program import Xray

XRAY, ROUTER = "xray", "sb-router"   # имена ядер: exe без .exe, каталоги bin\<имя>\; xray — и раздел cores.toml
_DIR = Path(sys.argv[0]).resolve().parent  # каталог run.pyw или собранного exe
_CORES = paths.CONFIG / "cores.toml"  # версии ядер сборки (deploy/fetch_cores.py) — проверенные
_NUMBER = re.compile(r"\d+(?:\.\d+)+")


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


def number(version: str) -> str:
    """Номер из строки `version` ядра: «Xray 26.11.9 (Xray, …) …», «sb-router, sing-box v1.14.2»; нет — вся строка."""
    return m.group() if (m := _NUMBER.search(version)) else version


def _release(version: str) -> list[int]:
    return [int(n) for n in version.split(".")]


def _outdated(version: str) -> str:
    """Ошибка, если xray (строка `version`) старее min_version; пусто — подходит или номера в строке нет."""
    got, low = number(version), min_version()
    old = _NUMBER.search(version) and _release(got) < _release(low)
    return T.xray.outdated.format(got=got, min=low) if old else ""


def check_xray(path: str) -> tuple[bool, str]:
    """(True, версия) или (False, что не так, в том числе версия старее min_version)."""
    ok, line = _check(path, missing(path), Xray)
    problem = _outdated(line) if ok else ""
    return (False, problem) if problem else (ok, line)


def usable_xray(path: str) -> tuple[str, str]:
    """(какой xray запускать, предупреждение): path из настроек, а если он старее min_version — встроенный. Запускает
    `version`, если path — не встроенный."""
    own = find_exe(XRAY)
    if not own or Path(path) == Path(own):
        return path, ""
    ok, line = _check(path, missing(path), Xray)
    if ok and (problem := _outdated(line)):
        ok, line = check_xray(own)
        if ok:
            return own, T.xray.fallback.format(problem=problem, version=number(line))
    return path, ""


def check_router(path: str) -> tuple[bool, str]:
    """(True, строка с версией sing-box) или (False, что не так)."""
    return _check(path, router_missing(path), SingBox)


def _tested(name: str) -> str:
    """Версия name из cores.toml; пусто — файла нет."""
    try:
        return tomllib.loads(_CORES.read_text("utf-8"))[name]["version"]
    except (OSError, tomllib.TOMLDecodeError, KeyError):
        return ""


def untested(name: str, version: str) -> str:
    """Предупреждение, если версия ядра (строка `version`) не из cores.toml; пусто — та же или сравнивать не с чем."""
    want, got = _tested(name), number(version)
    return T.process.untested.format(name=name, got=got, version=want) if want and got != want else ""
