"""Именованный пул потоков для фоновых задач."""
from __future__ import annotations

import contextlib
from collections.abc import Iterable
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from typing import Callable

from .events import Event


def join(futures: Iterable[Future[None]]) -> None:
    """Ждёт задачи пулов; отменённые закрытием пула не ждёт — concurrent.futures.wait на них висит вечно и не даёт
    процессу выйти."""
    for f in futures:
        with contextlib.suppress(CancelledError):
            f.result()


class ThreadPool:
    """Исключение задачи — post_event(Event.ERROR, "Тип: сообщение"), а не молча оставшийся Future.
    Однопоточный пул выполняет задачи строго по очереди. close отменяет ожидающие задачи и те, что придут позже:
    процессы ядер останавливаются после пулов и ещё шлют события."""

    def __init__(self, name: str, workers: int, post_event: Callable[..., None]) -> None:
        self._executor = ThreadPoolExecutor(workers, thread_name_prefix=name)
        self._post_event = post_event
        self._closed = False

    def submit(self, fn: Callable, *args) -> Future[None]:
        """Future — чтобы дождаться задачи; исключение в него не попадает."""
        if self._closed:
            late: Future[None] = Future()
            late.cancel()
            return late
        return self._executor.submit(self._run, fn, args)

    def _run(self, fn: Callable, args: tuple) -> None:
        try:
            fn(*args)
        except Exception as e:  # noqa: BLE001 — ошибка показывается пользователю
            self._post_event(Event.ERROR, f"{type(e).__name__}: {e}")

    def close(self) -> None:
        self._closed = True
        self._executor.shutdown(wait=False, cancel_futures=True)
