"""Именованный пул потоков для фоновых задач."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Callable


class ThreadPool:
    """Исключение задачи — emit("error", "Тип: сообщение"), а не молча оставшийся Future.
    Однопоточный пул выполняет задачи строго по очереди."""

    def __init__(self, name: str, workers: int, emit: Callable[..., None]) -> None:
        self._executor = ThreadPoolExecutor(workers, thread_name_prefix=name)
        self._emit = emit

    def submit(self, fn: Callable, *args) -> None:
        self._executor.submit(self._run, fn, args)

    def _run(self, fn: Callable, args: tuple) -> None:
        try:
            fn(*args)
        except Exception as e:  # noqa: BLE001 — ошибка показывается пользователю
            self._emit("error", f"{type(e).__name__}: {e}")

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)
