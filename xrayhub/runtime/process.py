"""Обвязка subprocess: процессы без окна консоли, пайпы, завершение."""
from __future__ import annotations

import contextlib
import subprocess
from dataclasses import dataclass
from typing import Iterator

from .. import winapi


@dataclass
class Result:
    code: int
    out: str
    err: str


class Process:
    """Дочерний процесс без окна консоли. `run` — разовая команда с ожиданием результата.

    Экземпляр — долгоживущий процесс: stdout и stderr объединены, stdin получает данные один раз и закрывается.
    На Windows он привязан к жизни XrayHub (Job Object). OSError — не удалось запустить."""

    @staticmethod
    def run(argv: list[str], stdin: bytes | None = None, cwd: str | None = None, env: dict[str, str] | None = None,
            timeout: float = 10) -> Result:
        """Разовая команда. Ошибка запуска — OSError, таймаут — TimeoutError (процесс убивается)."""
        try:
            r = subprocess.run(argv, input=stdin, capture_output=True, cwd=cwd, env=env, timeout=timeout,
                               creationflags=winapi.CREATE_NO_WINDOW)
        except subprocess.TimeoutExpired as e:
            raise TimeoutError(f"нет ответа за {timeout} с") from e
        return Result(r.returncode, r.stdout.decode(errors="replace"), r.stderr.decode(errors="replace"))

    def __init__(self, argv: list[str], stdin: bytes | None = None, cwd: str | None = None,
                 env: dict[str, str] | None = None) -> None:
        self._p = subprocess.Popen(
            argv, stdin=subprocess.DEVNULL if stdin is None else subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            cwd=cwd, env=env, creationflags=winapi.CREATE_NO_WINDOW,
        )
        winapi.bind_to_lifetime(self._p)
        if stdin is not None:
            with contextlib.suppress(BrokenPipeError):  # процесс уже завершился, причина — в его выводе
                with self._p.stdin as pipe:
                    pipe.write(stdin)

    @property
    def returncode(self) -> int | None:
        return self._p.poll()

    def lines(self) -> Iterator[str]:
        """Непустые строки вывода; блокирует до завершения процесса."""
        for raw in self._p.stdout:
            line = raw.decode(errors="replace").rstrip()
            if line:
                yield line

    def stop(self, timeout: float = 3) -> None:
        if self._p.poll() is not None:
            return
        self._p.terminate()  # Windows: TerminateProcess; остальные ОС: SIGTERM
        try:
            self._p.wait(timeout)
        except subprocess.TimeoutExpired:
            self._p.kill()
            self._p.wait()
