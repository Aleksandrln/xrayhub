"""Именованный пул потоков для фоновых задач."""
from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from typing import Callable

from .events import Event


class ThreadPool:
    """Исключение задачи — post_event(Event.ERROR, "Тип: сообщение"), а не молча оставшийся Future.
    Однопоточный пул выполняет задачи строго по очереди."""

    def __init__(self, name: str, workers: int, post_event: Callable[..., None]) -> None:
        self._executor = ThreadPoolExecutor(workers, thread_name_prefix=name)
        self._post_event = post_event

    def submit(self, fn: Callable, *args) -> Future[None]:
        """Future — чтобы дождаться задачи; исключение в него не попадает."""
        return self._executor.submit(self._run, fn, args)

    def _run(self, fn: Callable, args: tuple) -> None:
        try:
            fn(*args)
        except Exception as e:  # noqa: BLE001 — ошибка показывается пользователю
            self._post_event(Event.ERROR, f"{type(e).__name__}: {e}")

    def close(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)
