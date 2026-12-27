"""Процессы ОС через psutil: запущенные, строка запуска. Работает и вне Windows."""
from __future__ import annotations

import shlex
import subprocess
import sys

import psutil


def running() -> list[tuple[str, str]]:
    """Запущенные процессы: (имя exe, полный путь). Путь пустой, если к процессу нет доступа."""
    return [(p.info["name"], p.info["exe"] or "") for p in psutil.process_iter(["name", "exe"]) if p.info["name"]]


def command_line(pid: int) -> str:
    """Строка запуска процесса; нет доступа (процесс с правами выше) или он завершился — пусто. В Windows psutil
    разбирает строку на аргументы, здесь она собирается обратно: кавычки могут отличаться от исходных."""
    try:
        args = psutil.Process(pid).cmdline()
    except psutil.Error:
        return ""
    return subprocess.list2cmdline(args) if sys.platform == "win32" else shlex.join(args)
