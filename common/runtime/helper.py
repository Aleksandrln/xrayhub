"""Командная строка посредника sing-box с правами администратора: `run.pyw --tun-helper <порт> <токен> <язык>`
(в сборке — `XrayHub.exe --tun-helper …`). Связь с посредником — engine/singbox/host.py."""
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
    lang: str   # язык сообщений посредника — как у приложения (common.texts.current)

    def argv(self) -> list[str]:
        return [_HELPER_FLAG, str(self.port), self.token, self.lang]


def parse(argv: list[str]) -> Args | None:
    """Аргументы посредника; None — запущен не посредник."""
    if _HELPER_FLAG not in argv:
        return None
    i = argv.index(_HELPER_FLAG)
    return Args(int(argv[i + 1]), argv[i + 2], argv[i + 3])


def spawn(args: Args) -> bool:
    """Посредник — этот же run.pyw под pythonw или собранный exe, через UAC. False — запуск отклонён."""
    if getattr(sys, "frozen", False):  # PyInstaller: sys.executable — сам XrayHub.exe
        return winapi.run_as_admin(sys.executable, args.argv())
    return winapi.run_as_admin(_PYTHON, [str(_PROGRAM), *args.argv()])
