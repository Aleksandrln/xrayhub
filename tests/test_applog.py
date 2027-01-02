"""common/applog.py: файл лога, перенос большого лога при запуске и при переполнении, исключения потоков и
подписчиков событий ядра."""
import faulthandler
import sys
import threading

import pytest

from app.services.ports import Ports
from app.state.models import Settings
from common import applog
from common.threads import ThreadPool
from engine.status import CoreEvents, State


@pytest.fixture
def log(tmp_path, monkeypatch):
    for name in ("excepthook", "unraisablehook"):
        monkeypatch.setattr(sys, name, getattr(sys, name))
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    path = tmp_path / "xrayhub.log"
    yield path
    faulthandler.disable()
    applog._logfile.close()
    monkeypatch.setattr(applog, "_logfile", None)


def test_old_log_kept(log, monkeypatch):
    log.write_text("прошлый сеанс\n", "utf-8")
    monkeypatch.setattr(applog, "_KEEP", 5)
    applog.start(log)
    assert log.with_suffix(".old.log").read_text("utf-8") == "прошлый сеанс\n"
    assert "запуск:" in log.read_text("utf-8")


def test_overflow_kept_in_old_log(log, monkeypatch):
    applog.start(log)
    applog.write("до переполнения")
    monkeypatch.setattr(applog, "_MAX", 5)
    applog.write("после")
    assert "до переполнения" in log.with_suffix(".old.log").read_text("utf-8")
    text = log.read_text("utf-8")
    assert "после" in text and "до переполнения" not in text


def test_write_and_thread_exception(log):
    applog.start(log)
    applog.write("строка\nвторая")

    def fail():
        raise ValueError("сломалось")

    t = threading.Thread(target=fail, name="conns_0")
    t.start()
    t.join()
    text = log.read_text("utf-8")
    assert "строка\nвторая\n" in text
    assert "[сбой] поток conns_0" in text and "ValueError: сломалось" in text


def test_forward(monkeypatch):
    """Без файла лога (посредник) исключения потоков — в send; связь потеряна — молча."""
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    monkeypatch.setattr(applog, "_forward", None)
    sent = []

    def fail():
        raise KeyError("lang")

    def run():
        t = threading.Thread(target=fail, name="router-watchdog")
        t.start()
        t.join()

    applog.forward(sent.append)
    run()
    assert len(sent) == 1 and sent[0].startswith("поток router-watchdog\n") and sent[0].endswith("KeyError: 'lang'")

    def lost(text):
        raise BrokenPipeError

    applog.forward(lost)
    applog.crash("место", KeyError("x"))


def test_core_event_exception(log):
    """Ошибка подписчика — в файле лога со стеком, поток ядра продолжает работу."""
    applog.start(log)

    def fail(kind, data):
        raise TypeError("лишнее поле")

    events = CoreEvents(fail)
    events.set_state(State.RUNNING)
    text = log.read_text("utf-8")
    assert events.state == State.RUNNING
    assert "[сбой] событие ядра «state»" in text and "TypeError: лишнее поле" in text and "in fail" in text


def test_exit_with_failed_core(log):
    """Выход при упавшем ядре: пул маршрутизации уже закрыт (Controller.close) — это не сбой."""
    applog.start(log)
    ops = ThreadPool("ops", 1, lambda *e: None)
    ports = Ports(Settings(), lambda *e: None, lambda: ops.submit(print), lambda stats: None)
    ports.core._events.set_state(State.FAILED, "причина")
    ops.close()
    ports.close()
    assert ports.status.state == State.STOPPED and "[сбой]" not in log.read_text("utf-8")
