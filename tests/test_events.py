"""Виды событий окна (common.events.Event) и ядер (engine.status.CoreEvent) ↔ обработчики и места отправки."""
import re
from pathlib import Path

from common.events import Event
from gui.window import MainWindow

_ROOT = Path(__file__).resolve().parent.parent


def test_every_event_handled():
    assert [e for e in Event if not callable(getattr(MainWindow, f"_on_{e}", None))] == []


def test_no_string_kinds():
    """post_event и CoreEvents.send — только с Event и CoreEvent: строка не сверяется с обработчиками до запуска."""
    found = [f"{p.relative_to(_ROOT)}:{n}" for p in [*_ROOT.glob("[!t]*/**/*.py"), _ROOT / "run.pyw"] if ".venv" not in p.parts
             for n, line in enumerate(p.read_text("utf-8").splitlines(), 1)
             if re.search(r"(post_event|_events\.send)\(\s*['\"]", line)]
    assert found == []
