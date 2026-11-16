from __future__ import annotations

from types import SimpleNamespace

from app.controller import Controller
from app.state.models import GROUP, Group, Rule
from app.state.store import Store
from engine.routing.plan import BLOCK
from common.texts import T
from gui.pages.groups import counters
from gui.pages.groups.shared import _chips, apps_row
from gui.pages.rules import _off_group, _rule_sections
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
    g, auto = Group("g"), Group("a", auto_port=True)
    c.store.groups[:] = [auto, g]
    rules = [Rule(processes=["d.exe"]), Rule(processes=["a.exe"], action=GROUP, group_id=auto.id),
             Rule(processes=["g.exe"], action=GROUP, group_id=g.id, enabled=False),
             Rule(processes=["x.exe"], action=GROUP, group_id="gone"), Rule(processes=["b.exe"], action=BLOCK)]
    d, a, gr, gone, b = rules

    def split(by):
        return [(key, [r.id for r in part]) for key, _, part in _rule_sections(c, rules, by)]

    assert split("group") == [(f"group:g:{auto.id}", [a.id]), (f"group:g:{g.id}", [gr.id]),  # в порядке групп
                              ("group:gone", [gone.id]), ("group:direct", [d.id]), ("group:block", [b.id])]
    assert split("kind") == [("kind:group", [a.id, gr.id, gone.id]), ("kind:direct", [d.id]), ("kind:block", [b.id])]
    auto.enabled, g.enabled = False, True  # правило выключенной группы — среди выключенных
    assert split("state") == [("state:on", [d.id, gone.id, b.id]), ("state:off", [a.id, gr.id])]
    assert split("none") == [("none", [r.id for r in rules])]
    assert _rule_sections(c, [], "group") == [] and _rule_sections(c, [], "none") == []


def test_off_group():
    on, off = Group("on", enabled=True), Group("off", enabled=False)
    store = SimpleNamespace(groups=SimpleNamespace(get={on.id: on, off.id: off}.get))
    assert _off_group(store, Rule(action=GROUP, group_id=off.id)) is off
    assert _off_group(store, Rule(action=GROUP, group_id=on.id)) is None
    assert _off_group(store, Rule(action=GROUP, group_id="gone")) is None
    assert _off_group(store, Rule(action=BLOCK, group_id=off.id)) is None



def test_counters_volume():
    """Объём за интервал — к группе по её текущему порту; сброс группы не меняет общий объём, сброс всех — обнуляет."""
    a, b = Group("a", port=1), Group("b", port=2)
    c = counters.Counters()

    def tick(**ports):
        c.add([a, b], {int(p[1:]): {"up_bytes": u, "down_bytes": d} for p, (u, d) in ports.items()})

    tick(p1=(10, 100), p2=(1, 10), p3=(500, 500))
    assert c.volume == {a.id: (10, 100), b.id: (1, 10)} and c.total == (11, 110)
    a.port = 3
    tick(p1=(7, 7), p3=(10, 20))
    assert c.volume[a.id] == (20, 120) and c.total == (21, 130)
    c.reset(a.id)
    tick(p3=(1, 0))
    assert c.volume[a.id] == (1, 0) and c.total == (22, 130)
    c.reset()
    assert c.volume == {} and c.total == (0, 0)


def test_traffic_cells():
    """Ряд скорости пуст, пока группа не работает; единица — по большему числу ряда."""
    cells = counters.traffic_cells(None, (900, 2560))
    assert cells[:5] == ["", "", "", "0.9", "2.5"]
    cells = counters.traffic_cells((0, 2 * 1024 ** 2), (0, 0))
    assert cells[:2] == ["0.0", "2.0"] and cells[3:5] == ["0", "0"]


def test_chips():
    [on] = _chips(Rule(processes=["a.exe"]), False, False)
    assert (on["off"], on["hint"], on["count"]) == (False, "", "")
    many = Rule(processes=["a.exe", "b.exe"], enabled=False)
    [off] = _chips(many, False, False)
    assert off["off"] and off["hint"] == f"{T.groups.app_disabled}\na.exe, b.exe"
    assert (off["name"], off["count"]) == ("a.exe", "2")
    a, b = _chips(many, False, True)
    assert (a["name"], b["name"], a["count"]) == ("a.exe", "b.exe", "")
    assert a["key"] == b["key"] == many.id and (a["exe"], b["exe"], off["exe"]) == ("a.exe", "b.exe", "")
    assert a["stay"] == T.groups.drop_stay.format(n=1) and off["stay"] == ""
    [named] = _chips(Rule(name="Moba", processes=["a.exe", "b.exe"]), False, False)
    assert (named["name"], named["count"]) == ("Moba", "2")


def test_apps_row_folds_with_card():
    """Свёрнутая группа — правила нескольких exe одним чипом, раскрытая — чип на каждый exe."""
    rules = [Rule(processes=["a.exe", "b.exe", "c.exe"]), Rule(processes=["d.exe"]), Rule(processes=["e.exe"])]
    row = apps_row(Group("g"), rules, None, False)
    assert [c["name"] for c in row["chips"]] == ["a.exe", "d.exe"] and row["more"] == T.groups.more.format(n=1)
    assert [c["name"] for c in row["apps"]] == ["a.exe", "b.exe", "c.exe", "d.exe", "e.exe"]
