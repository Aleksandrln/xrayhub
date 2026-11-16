"""Обвязка subprocess: исполняемый файл, его процесс без окна консоли, пайпы, завершение."""
from __future__ import annotations

import contextlib
import subprocess
from typing import Iterator

from common import winapi
from common.texts import T
from .models import Executable, Result


class Process:
    """Один исполняемый файл: долгоживущий процесс (`start`, не больше одного) и разовые команды
    того же файла (`run`). OSError — не удалось запустить.

    Долгоживущий процесс: stdout и stderr объединены, stdin получает данные один раз и закрывается.
    На Windows он привязан к жизни XrayHub (Job Object)."""

    def __init__(self, exe: Executable) -> None:
        self._exe = exe
        self._p: subprocess.Popen | None = None

    def _path(self) -> str:
        """Путь к файлу; пустой — FileNotFoundError (запуск пустого пути даёт PermissionError без причины)."""
        if not self._exe.path:
            raise FileNotFoundError(self._exe.path)
        return self._exe.path

    def start(self, args: list[str], stdin: bytes | None = None) -> None:
        """Запустить процесс, предыдущий завершается."""
        self.stop()
        self._p = subprocess.Popen(
            [self._path(), *args], stdin=subprocess.DEVNULL if stdin is None else subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            cwd=self._exe.cwd, env=self._exe.env, creationflags=winapi.CREATE_NO_WINDOW,
        )
        winapi.bind_to_lifetime(self._p)
        if stdin is not None:
            with contextlib.suppress(BrokenPipeError):  # процесс уже завершился, причина — в его выводе
                with self._p.stdin as pipe:
                    pipe.write(stdin)

    def run(self, args: list[str], stdin: bytes | None = None, timeout: float = 10) -> Result:
        """Разовая команда, независимая от процесса `start`. Таймаут — TimeoutError (команда убивается)."""
        try:
            r = subprocess.run([self._path(), *args], input=stdin, capture_output=True, cwd=self._exe.cwd,
                               env=self._exe.env, timeout=timeout, creationflags=winapi.CREATE_NO_WINDOW)
        except subprocess.TimeoutExpired as e:
            raise TimeoutError(T.process.timeout.format(sec=timeout)) from e
        return Result(r.returncode, r.stdout.decode(errors="replace"), r.stderr.decode(errors="replace"))

    @property
    def alive(self) -> bool:
        return self._p is not None and self._p.poll() is None

    @property
    def returncode(self) -> int | None:
        return self._p.poll() if self._p else None

    def lines(self) -> Iterator[str]:
        """Непустые строки вывода текущего процесса; итерация блокирует до его завершения.
        Итератор привязан к процессу на момент вызова, перезапуск его не переключает."""
        p = self._p

        def gen() -> Iterator[str]:
            for raw in p.stdout if p else ():
                line = raw.decode(errors="replace").rstrip()
                if line:
                    yield line
        return gen()

    def stop(self, timeout: float = 3) -> None:
        p = self._p
        if p is None or p.poll() is not None:
            return
        p.terminate()  # Windows: TerminateProcess; остальные ОС: SIGTERM
        try:
            p.wait(timeout)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
