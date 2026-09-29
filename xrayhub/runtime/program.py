"""Программа, запускаемая дочерним процессом: хранит запущенный экземпляр и его вывод, завершает его."""
from __future__ import annotations

import collections
import threading
import time
from pathlib import Path
from typing import Callable, Self

from .process import Process, Result


class Program:
    """Исполняемый файл и не больше одного его запущенного экземпляра.

    Вывод читает фоновый поток: строки идут в on_line (из этого потока) и в хвост `last_lines`.
    Пайп дочитывается всегда, иначе процесс встанет на заполненном буфере."""

    def __init__(self, exe: str, cwd: str | None = None, env: dict[str, str] | None = None,
                 on_line: Callable[[str], None] | None = None, tail: int = 300) -> None:
        self._exe, self._cwd, self._env, self._on_line = exe, cwd, env, on_line
        self._tail: collections.deque[str] = collections.deque(maxlen=tail)
        self._proc: Process | None = None
        self._reader: threading.Thread | None = None

    def spawn(self, args: list[str], stdin: bytes | None = None) -> None:
        """Запустить экземпляр, предыдущий завершается. OSError — не удалось запустить."""
        self.stop()
        self._tail.clear()
        self._proc = Process([self._exe, *args], stdin, self._cwd, self._env)
        self._reader = threading.Thread(target=self._read, args=(self._proc,),
                                        name=f"{Path(self._exe).stem}-out", daemon=True)
        self._reader.start()

    def call(self, args: list[str], stdin: bytes | None = None, timeout: float = 10) -> Result:
        """Разовая команда той же программы, независимая от запущенного экземпляра."""
        return Process.run([self._exe, *args], stdin, self._cwd, self._env, timeout)

    def stop(self) -> None:
        if self._proc:
            self._proc.stop()
        if self._reader:
            self._reader.join(1)  # хвост старого экземпляра не должен попасть в новый

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    @property
    def returncode(self) -> int | None:
        return self._proc.returncode if self._proc else None

    def wait_until(self, check: Callable[[], bool], timeout: float, interval: float = 0.2) -> bool:
        """Ждать, пока check() вернёт True. False — таймаут или экземпляр завершился."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self.alive:
                return False
            if check():
                return True
            time.sleep(interval)
        return False

    def last_lines(self, n: int) -> str:
        """Для завершившегося экземпляра сначала ждёт, пока поток дочитает пайп."""
        if self._reader and not self.alive:
            self._reader.join(1)
        return "\n".join(list(self._tail)[-n:])

    def _read(self, proc: Process) -> None:
        for line in proc.lines():
            self._tail.append(line)
            if self._on_line:
                try:
                    self._on_line(line)
                except Exception:  # noqa: BLE001 — иначе поток встанет, пайп переполнится и процесс зависнет
                    pass

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc) -> None:
        self.stop()
