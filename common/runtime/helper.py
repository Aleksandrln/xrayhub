"""Командная строка посредника sing-box с правами администратора: `run.pyw --tun-helper <порт> <токен>`
(в сборке — `XrayHub.exe --tun-helper …`). Связь с посредником — engine/singbox/remote.py. program_argv — и для
автозапуска (common/autostart.py)."""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from common import winapi

_HELPER_FLAG = "--tun-helper"
_PROGRAM = Path(sys.argv[0]).resolve()  # run.pyw или собранный exe
# Интерпретатор посредника: pythonw — без консоли.
_PYTHONW = Path(sys.executable).with_name("pythonw.exe")
_PYTHON = str(_PYTHONW) if _PYTHONW.is_file() else sys.executable


@dataclass(frozen=True)
class Args:
    port: int   # 127.0.0.1:<порт> — приложение ждёт подключения посредника
    token: str  # первое сообщение посредника: подключение — от него, а не от чужой программы

    def argv(self) -> list[str]:
        return [_HELPER_FLAG, str(self.port), self.token]


def parse(argv: list[str]) -> Args | None:
    """Аргументы посредника; None — запущен не посредник."""
    if _HELPER_FLAG not in argv:
        return None
    i = argv.index(_HELPER_FLAG)
    return Args(int(argv[i + 1]), argv[i + 2])


def program_argv(args: list[str]) -> list[str]:
    """Запуск этой программы: собранный exe или run.pyw под pythonw."""
    if getattr(sys, "frozen", False):  # PyInstaller: sys.executable — сам XrayHub.exe
        return [sys.executable, *args]
    return [_PYTHON, str(_PROGRAM), *args]


def spawn(args: Args) -> int:
    """Посредник — этот же run.pyw под pythonw или собранный exe, через UAC. Дескриптор процесса
    (winapi.wait_process); 0 — запуск отклонён."""
    exe, *argv = program_argv(args.argv())
    return winapi.run_as_admin(exe, argv)
