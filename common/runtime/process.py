"""Обвязка subprocess: исполняемый файл, его процесс без окна консоли, пайпы, завершение."""
from __future__ import annotations

import contextlib
import subprocess
import threading
from typing import Iterator

from common import winapi
from common.texts import T
from .models import Executable, Result


class Process:
    """Один исполняемый файл: долгоживущий процесс (`start`, не больше одного) и разовые команды
    того же файла (`run`). OSError — не удалось запустить.

    Долгоживущий процесс: stdout и stderr объединены, stdin получает данные один раз и закрывается. С talk — это
    канал команд: stdin открыт до stop (write), stderr — отдельно. На Windows он привязан к жизни XrayHub
    (Job Object)."""

    def __init__(self, exe: Executable) -> None:
        self._exe = exe
        self._p: subprocess.Popen | None = None
        self._stdin_lock = threading.Lock()

    def _path(self) -> str:
        """Путь к файлу; пустой — FileNotFoundError (запуск пустого пути даёт PermissionError без причины)."""
        if not self._exe.path:
            raise FileNotFoundError(self._exe.path)
        return self._exe.path

    def start(self, args: list[str], stdin: bytes | None = None, talk: bool = False) -> None:
        """Запустить процесс, предыдущий завершается."""
        self.stop()
        self._p = subprocess.Popen(
            [self._path(), *args], stdin=subprocess.PIPE if talk or stdin is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE if talk else subprocess.STDOUT,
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

    def write(self, data: bytes) -> None:
        """В stdin процесса, запущенного с talk; из любого потока. OSError — процесс завершился."""
        with self._stdin_lock:
            try:
                self._p.stdin.write(data)
                self._p.stdin.flush()
            except ValueError as e:  # stdin закрыт: stop
                raise BrokenPipeError(str(e)) from e

    def lines(self, err: bool = False) -> Iterator[str]:
        """Непустые строки вывода текущего процесса (err — stderr, с talk); итерация блокирует до его завершения.
        Итератор привязан к процессу на момент вызова, перезапуск его не переключает."""
        p = self._p

        def gen() -> Iterator[str]:
            for raw in (p.stderr if err else p.stdout) if p else ():
                line = raw.decode(errors="replace").rstrip()
                if line:
                    yield line
        return gen()

    def _hang_up(self, p: subprocess.Popen, timeout: float) -> bool:
        """Закрыть канал команд: процесс завершается сам. False — не завершился или не читает stdin."""
        if not self._stdin_lock.acquire(timeout=timeout):
            return False
        try:
            with contextlib.suppress(OSError):
                p.stdin.close()
            p.wait(timeout)
            return True
        except subprocess.TimeoutExpired:
            return False
        finally:
            self._stdin_lock.release()

    def stop(self, timeout: float = 3) -> None:
        p = self._p
        if p is None or p.poll() is not None or p.stderr and self._hang_up(p, timeout):
            return
        p.terminate()  # Windows: TerminateProcess; остальные ОС: SIGTERM
        try:
            p.wait(timeout)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
