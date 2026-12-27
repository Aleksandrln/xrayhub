"""Интерфейс управления процессом программы: запуск, общение, вывод, ожидание, завершение."""
from __future__ import annotations

import collections
import threading
import time
from pathlib import Path
from typing import Callable, Iterator, Self

from .models import Executable, Result
from .process import Process


class Program:
    """Управляет `Process`: запуск и остановка, разовые команды, вывод и ожидание запущенного процесса.

    Вывод читает фоновый поток: строки идут в on_line (из этого потока) и в хвост `last_lines`. Процесс, который
    отвечает на команды (spawn с on_answer), пишет ответы в stdout, а вывод для лога — в stderr: потоков два.
    Пайпы дочитываются всегда, иначе процесс встанет на заполненном буфере."""

    def __init__(self, exe: Executable, on_line: Callable[[str], None] | None = None, tail: int = 300) -> None:
        self._proc = Process(exe)
        self._reader_name, self._on_line = f"{Path(exe.path).stem}-out", on_line
        self._tail: collections.deque[str] = collections.deque(maxlen=tail)
        self._readers: list[threading.Thread] = []

    def spawn(self, args: list[str], stdin: bytes | None = None,
              on_answer: Callable[[str | None], None] | None = None) -> None:
        """Запустить процесс, предыдущий завершается. on_answer — процесс принимает команды (write): строки его stdout,
        None — вывод кончился, процесс завершается. OSError — не удалось запустить."""
        self.stop()  # и дождаться потоков чтения: хвост старого процесса не должен попасть в новый
        self._tail.clear()
        self._proc.start(args, stdin, talk=on_answer is not None)
        self._readers = [threading.Thread(target=self._read, args=(self._proc.lines(err=on_answer is not None),),
                                          name=self._reader_name, daemon=True)]
        if on_answer:
            self._readers.append(threading.Thread(target=self._read_answers, args=(self._proc.lines(), on_answer),
                                                  name=f"{self._reader_name}-answers", daemon=True))
        for t in self._readers:
            t.start()

    def write(self, line: str) -> None:
        """Команда процессу, запущенному с on_answer. OSError — он завершился."""
        self._proc.write(line.encode() + b"\n")

    def call(self, args: list[str], stdin: bytes | None = None, timeout: float = 10) -> Result:
        """Разовая команда того же исполняемого файла, независимая от запущенного процесса."""
        return self._proc.run(args, stdin, timeout)

    def stop(self) -> None:
        self._proc.stop()
        self._join()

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
        if not self.alive:
            self._join()
        return "\n".join(list(self._tail)[-n:])

    def _join(self) -> None:
        for t in self._readers:
            if t is not threading.current_thread():
                t.join(1)

    @staticmethod
    def _read_answers(lines: Iterator[str], on_answer: Callable[[str | None], None]) -> None:
        for line in lines:
            on_answer(line)
        on_answer(None)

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
