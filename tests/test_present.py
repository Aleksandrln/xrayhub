from __future__ import annotations

from types import SimpleNamespace

from app.controller import Controller
from app.state.models import AUTO_GROUP, GROUP, Group, Rule
from app.state.store import Store
from engine.routing.plan import BLOCK
from gui.pages.groups import counters
from gui.pages.rules import _rule_sections
from gui.present import rule_speeds


def test_rule_speeds_by_selector():
    items = [{"id": "1", "chains": ["xr-g-1", "sel-g-1"]}, {"id": "2", "chains": ["direct", "sel-g-1"]},
             {"id": "3", "chains": ["xr-g-3", "sel-g-3"]},
             {"id": "4", "chains": ["direct"]},             # ядра XrayHub
             {"id": "5", "chains": ["xr-g-3", "sel-g-3"]}]  # скорости нет
    speeds = {str(i): SimpleNamespace(down=float(i)) for i in range(1, 5)}
    routing = SimpleNamespace(rule_of=lambda chains: {"sel-g-1": "a", "sel-g-3": "b"}.get(chains[-1], ""))
    ctrl = SimpleNamespace(conns=SimpleNamespace(items=items, speeds=speeds), routing=routing)
    assert rule_speeds(ctrl) == {"a": 3.0, "b": 3.0}


def test_rule_sections(tmp_path):
    c = Controller(Store(tmp_path))
    g, auto = Group("g"), Group("a", kind=AUTO_GROUP)
    c.store.groups[:] = [auto, g]
    rules = [Rule(processes=["d.exe"]), Rule(processes=["a.exe"], action=GROUP, group_id=auto.id),
             Rule(processes=["g.exe"], action=GROUP, group_id=g.id, enabled=False),
             Rule(processes=["x.exe"], action=GROUP, group_id="gone"), Rule(processes=["b.exe"], action=BLOCK)]
    d, a, gr, gone, b = rules

    def split(by):
        return [(key, [r.id for r in part]) for key, _, part in _rule_sections(c, rules, by)]

    assert split("group") == [(f"group:g:{g.id}", [gr.id]), (f"group:g:{auto.id}", [a.id]),
                              ("group:gone", [gone.id]), ("group:direct", [d.id]), ("group:block", [b.id])]
    assert split("kind") == [("kind:groups", [gr.id, gone.id]), ("kind:autos", [a.id]), ("kind:direct", [d.id]),
                             ("kind:block", [b.id])]
    assert split("state") == [("state:on", [d.id, a.id, gone.id, b.id]), ("state:off", [gr.id])]
    assert split("none") == [("none", [r.id for r in rules])]
    assert _rule_sections(c, [], "group") == []



def test_counters_volume(monkeypatch):
    """Объём группы — приращение Ports.volume её порта, в том числе после остановки; новый порт — без прежнего
    объёма; сброс группы не меняет общий объём, сброс всех — обнуляет."""
    a, b = Group("a", port=1), Group("b", port=2)
    up = {a.id, b.id}
    monkeypatch.setattr(counters, "group_status", lambda _c, g: ("", "green" if g.id in up else "grey"))
    monkeypatch.setattr(counters, "GREEN", "green")
    ports = SimpleNamespace(volume={1: (100, 1000), 2: (5, 50)})
    ctrl = SimpleNamespace(store=SimpleNamespace(groups=[a, b]), ports=ports)
    c = counters.Counters()
    c.track(ctrl)
    assert c.volume == {a.id: (0, 0), b.id: (0, 0)} and c.total == (0, 0)
    ports.volume = {1: (110, 1100), 2: (6, 60), 3: (500, 500)}
    c.track(ctrl)
    assert c.volume == {a.id: (10, 100), b.id: (1, 10)} and c.total == (11, 110)
    a.port = 3
    ports.volume = {1: (120, 1200), 2: (6, 60), 3: (510, 510)}
    c.track(ctrl)
    assert c.volume[a.id] == (10, 100) and c.total == (11, 110)
    ports.volume = {1: (120, 1200), 2: (6, 60), 3: (520, 530)}
    c.track(ctrl)
    assert c.volume[a.id] == (20, 120) and c.total == (21, 130)
    up.clear()
    c.track(ctrl)
    assert c.volume[a.id] == (20, 120) and c.total == (21, 130) and c.since == {}
    c.reset(a.id)
    ports.volume = {1: (120, 1200), 2: (6, 60), 3: (521, 530)}
    c.track(ctrl)
    assert c.volume[a.id] == (1, 0) and c.total == (22, 130)
    c.reset()
    c.track(ctrl)
    assert c.volume == {a.id: (0, 0), b.id: (0, 0)} and c.total == (0, 0)


def test_traffic_cells():
    """Ряд скорости пуст, пока группа не работает; единица — по большему числу ряда."""
    cells = counters.traffic_cells(None, (900, 2560))
    assert cells[:3] == ["", "", ""] and cells[3].endswith("0.9") and cells[4].endswith("2.5")
    cells = counters.traffic_cells((0, 2 * 1024 ** 2), (0, 0))
    assert cells[0].endswith("0.0") and cells[1].endswith("2.0") and cells[3].endswith("0")
