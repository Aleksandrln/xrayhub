"""Файл лога программы: строки страницы «Лог», необработанные исключения всех потоков, стеки Python при аварийном
завершении (faulthandler). Без консоли (pythonw, exe) туда же идёт stderr, в том числе нативный: паника Rust
в Slint пишется в него перед аварийным завершением процесса."""
from __future__ import annotations

import contextlib
import faulthandler
import os
import shutil
import sys
import threading
import time
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import TextIO

from . import winapi
from .texts import T

_KEEP = 1 << 20  # больше при запуске — лог становится .old.log: прошлый сеанс со сбоем не теряется на перезапуске
_MAX = 8 << 20  # больше во время работы — копия в .old.log, файл очищается

_logfile: TextIO | None = None
_old: Path | None = None  # xrayhub.old.log
_console: TextIO | None = None  # stderr консоли: исключения выводятся и туда
_forward: Callable[[str], None] | None = None  # процесс без своего лога: куда отдавать исключения (forward)
_writing = threading.Lock()


def _keep_old() -> None:
    """Копия переполненного лога в .old.log: открытый файл Windows не переименует, его держат и stdout/stderr."""
    try:
        _logfile.flush()
        shutil.copyfile(_logfile.name, _old)
    except OSError:
        pass  # .old.log занят или диск переполнен: лог всё равно очищается


def write(text: str) -> None:
    """Запись со временем до миллисекунд; многострочный текст — одной записью."""
    if not _logfile:
        return
    now = time.time()
    stamp = f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now))}.{int(now * 1000) % 1000:03}"
    with _writing:
        try:
            if _logfile.tell() > _MAX:
                _keep_old()
                _logfile.seek(0)
                _logfile.truncate()
            _logfile.write(f"{stamp} {text.rstrip()}\n")
        except (OSError, ValueError):
            pass  # диск переполнен или файл закрыт при выходе: лог не должен ронять программу


def crash(where: str, e: BaseException) -> None:
    """Исключение со стеком — в файл лога и в консоль или, без своего лога, — в forward."""
    text = "".join(traceback.format_exception(e))
    if _forward:
        with contextlib.suppress(OSError, ValueError):  # связь потеряна: отдать некому
            _forward(f"{where}\n{text.rstrip()}")
    write(f"{T.app.log_crash}{where}\n{text}")
    if _console:
        _console.write(text)


def _on_exception(tp: type[BaseException], e: BaseException, tb: object) -> None:
    crash(T.app.crash_unhandled, e)


def _on_thread_exception(args: threading.ExceptHookArgs) -> None:
    if args.exc_value is not None:
        crash(T.app.crash_thread.format(name=args.thread.name if args.thread else "?"), args.exc_value)


def _on_unraisable(u: sys.UnraisableHookArgs) -> None:
    """Исключение в __del__ и при освобождении объекта (pyo3: объект Slint освобождается не в своём потоке)."""
    if u.exc_value is not None:
        crash(u.err_msg or T.app.crash_unraisable.format(type=type(u.object).__name__), u.exc_value)


def forward(send: Callable[[str], None]) -> None:
    """Процесс без своего файла лога (посредник роутера): исключения потоков и crash — в send, приложению."""
    global _forward
    _forward = send
    threading.excepthook = _on_thread_exception


def start(path: Path) -> None:
    """Открыть лог и перехватить исключения и аварийное завершение. Вызывается один раз, до запуска потоков;
    каталог path уже есть."""
    global _logfile, _console, _old
    _old = path.with_suffix(".old.log")
    try:
        if path.exists() and path.stat().st_size > _KEEP:
            path.replace(_old)
        _logfile = open(path, "a", encoding="utf-8", errors="backslashreplace", buffering=1)  # открыт до выхода
    except OSError:
        return  # каталога нет или он недоступен для записи: программа работает без файла лога
    _console = sys.stderr
    if _console is None:
        for fd in (1, 2):
            os.dup2(_logfile.fileno(), fd)
        winapi.redirect_std(2)
        sys.stdout = sys.stderr = _logfile
    faulthandler.enable(_logfile, all_threads=True)
    sys.excepthook = _on_exception
    threading.excepthook = _on_thread_exception
    sys.unraisablehook = _on_unraisable
    write(T.app.log_start.format(argv=" ".join(sys.argv), pid=os.getpid(), version=sys.version.split()[0]))
