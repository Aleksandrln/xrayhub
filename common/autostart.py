"""Автозапуск при входе в Windows: значение XrayHub в HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run,
окно — свёрнутым в трей (MINIMIZED). Состояние компьютера: хранится только в реестре, не в state.json и не в архиве.
Значение удаляет и удаление MSI (deploy/config/xrayhub.wxs, RemoveAutostart)."""
from __future__ import annotations

import subprocess

from common import winapi
from common.runtime import helper

MINIMIZED = "--minimized"  # run.pyw: окно не показывается, если есть трей
_NAME = "XrayHub"


def command() -> str:
    return subprocess.list2cmdline(helper.program_argv([MINIMIZED]))


def enabled() -> bool:
    return bool(winapi.run_entry(_NAME))


def set_enabled(on: bool) -> None:
    """OSError — реестр не записан."""
    winapi.set_run_entry(_NAME, command() if on else "")
