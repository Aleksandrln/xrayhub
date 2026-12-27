"""Общее для тестов: файлы проекта, задачи пула без потоков, ожидание, потоки."""
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path

from common.threads import ThreadPool

ROOT = Path(__file__).resolve().parent.parent
# Модули в корне и пакеты (каталоги с __init__.py); tests и .venv не пакеты.
SOURCES = (sorted(ROOT.glob("*.py")) + sorted(f for i in ROOT.glob("*/__init__.py") for f in i.parent.rglob("*.py"))
           + [ROOT / "run.pyw"])


def run_now(_pool: ThreadPool, fn: Callable, *args) -> Future:
    """Вместо ThreadPool.submit: задача выполняется сразу, её исключение — в тест."""
    fn(*args)
    done = Future()
    done.set_result(None)
    return done


def wait_until(check: Callable[[], bool], timeout: float = 10) -> bool:
    """Ждёт check() не дольше timeout секунд; итог — выполнилось ли."""
    deadline = time.monotonic() + timeout
    while not (ok := check()) and time.monotonic() < deadline:
        time.sleep(0.1)
    return ok


def run_threads(*tasks: Callable[[], None]) -> None:
    """Каждая задача — в своём потоке; возвращается, когда закончились все."""
    threads = [threading.Thread(target=task) for task in tasks]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
