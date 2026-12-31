"""Fronts без xray: когда порт группы считается открытым."""
from common import loopback
from engine.xray import front
from engine.xray.config import FrontSpec


class _FakeXray:
    """Процесс без xray: жив от start до stop; пока ждут порт, вызывает waiting; opens — откроет ли он порт."""
    waiting, opens = staticmethod(lambda: None), True

    def __init__(self, exe, on_line):
        self.alive = False

    def start(self, config):
        self.alive = True

    def stop(self):
        self.alive = False

    def wait_until(self, check, timeout, interval):
        self.waiting()
        return self.opens


def test_up_only_after_port_opened(monkeypatch):
    """Порт работает, только когда передний его открыл: не при запуске, перезапуске и после неудачи."""
    seen, events = [], []
    monkeypatch.setattr(front, "Xray", _FakeXray)
    monkeypatch.setattr(loopback, "port_free", lambda port: True)
    monkeypatch.setattr(front.Fronts, "_ensure_watch", lambda self: None)
    fronts = front.Fronts("xray", lambda kind, data: events.append(data.get("ok")))
    monkeypatch.setattr(_FakeXray, "waiting", lambda self: seen.append(fronts.up(1)))
    fronts.apply({1: FrontSpec("127.0.0.1", 2, "u")})
    assert seen == [False] and fronts.up(1) and events == [True]
    fronts.restart({1})
    assert seen == [False, False] and fronts.up(1)
    monkeypatch.setattr(_FakeXray, "opens", False)
    fronts.restart({1})
    assert seen == [False] * 3 and not fronts.up(1) and events[-1] is False
    fronts.close()
