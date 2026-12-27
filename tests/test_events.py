"""Виды событий окна (common.events.Event) и ядер (engine.status.CoreEvent) ↔ обработчики и места отправки."""
import re

from common.events import Event
from gui.window import MainWindow
from helpers import ROOT, SOURCES


def test_every_event_handled():
    assert [e for e in Event if not callable(getattr(MainWindow, f"_on_{e}", None))] == []


def test_no_string_kinds():
    """post_event и CoreEvents.send — только с Event и CoreEvent: строка не сверяется с обработчиками до запуска."""
    found = [f"{p.relative_to(ROOT)}:{n}" for p in SOURCES
             for n, line in enumerate(p.read_text("utf-8").splitlines(), 1)
             if re.search(r"(post_event|_events\.send)\(\s*['\"]", line)]
    assert found == []
