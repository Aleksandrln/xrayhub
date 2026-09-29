"""Интерфейс управления процессом программы: запуск, общение, вывод, ожидание, завершение."""
from __future__ import annotations

import collections
import threading
import time
from pathlib import Path
from typing import Callable, Iterator, Self

from .process import Process, Result


class Program:
    """Управляет `Process`: запуск и остановка, разовые команды, вывод и ожидание запущенного процесса.

    Вывод читает фоновый поток: строки идут в on_line (из этого потока) и в хвост `last_lines`.
    Пайп дочитывается всегда, иначе процесс встанет на заполненном буфере."""

    def __init__(self, exe: str, cwd: str | None = None, env: dict[str, str] | None = None,
                 on_line: Callable[[str], None] | None = None, tail: int = 300) -> None:
        self._proc = Process(exe, cwd, env)
        self._reader_name, self._on_line = f"{Path(exe).stem}-out", on_line
        self._tail: collections.deque[str] = collections.deque(maxlen=tail)
        self._reader: threading.Thread | None = None

    def spawn(self, args: list[str], stdin: bytes | None = None) -> None:
        """Запустить процесс, предыдущий завершается. OSError — не удалось запустить."""
        self.stop()  # и дождаться потока чтения: хвост старого процесса не должен попасть в новый
        self._tail.clear()
        self._proc.start(args, stdin)
        self._reader = threading.Thread(target=self._read, args=(self._proc.lines(),),
                                        name=self._reader_name, daemon=True)
        self._reader.start()

    def call(self, args: list[str], stdin: bytes | None = None, timeout: float = 10) -> Result:
        """Разовая команда того же исполняемого файла, независимая от запущенного процесса."""
        return self._proc.run(args, stdin, timeout)

    def stop(self) -> None:
        self._proc.stop()
        if self._reader:
            self._reader.join(1)

    @property
    def alive(self) -> bool:
        return self._proc.alive

    @property
    def returncode(self) -> int | None:
        return self._proc.returncode

    def wait_until(self, check: Callable[[], bool], timeout: float, interval: float = 0.2) -> bool:
        """Ждать, пока check() вернёт True. False — таймаут или процесс завершился."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self.alive:
                return False
            if check():
                return True
            time.sleep(interval)
        return False

    def last_lines(self, n: int) -> str:
        """Для завершившегося процесса сначала ждёт, пока поток дочитает пайп."""
        if self._reader and not self.alive:
            self._reader.join(1)
        return "\n".join(list(self._tail)[-n:])

    def _read(self, lines: Iterator[str]) -> None:
        for line in lines:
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
