"""common/applog.py: файл лога, перенос большого лога при запуске и при переполнении, исключения потоков."""
import faulthandler
import sys
import threading

import pytest

from common import applog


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

