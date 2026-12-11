from __future__ import annotations

from types import SimpleNamespace

from app.controller import Controller
from app.state.models import GROUP, Group, Rule
from app.state.store import Store
from engine.routing.plan import BLOCK
from engine.status import PortStats
from common.texts import T
from gui.pages.groups import counters
from gui.pages.groups.shared import _exe_chips, _rule_chip, apps_row
from gui.pages.rules import _off_group, _rule_sections
from gui.present import off_fate, rule_speeds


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
    """«Сайты и сети» — первым разделом при любой группировке правил приложений."""
    c = Controller(Store(tmp_path))
    g, auto = Group("g"), Group("a", auto_port=True)
    c.store.groups[:] = [auto, g]
    rules = [Rule(domains=["x.com"]), Rule(processes=["d.exe"]), Rule(processes=["a.exe"], action=GROUP,
             group_id=auto.id), Rule(processes=["g.exe"], action=GROUP, group_id=g.id, enabled=False),
             Rule(processes=["x.exe"], action=GROUP, group_id="gone"), Rule(processes=["b.exe"], action=BLOCK),
             Rule(ports=[443], action=GROUP, group_id=g.id)]
    site, d, a, gr, gone, b, port = rules

    def split(by):
        return [(key, [r.id for r in part]) for key, _, part in _rule_sections(c, rules, by)]

    sites = ("sites", [site.id, port.id])
    assert split("group") == [sites, (f"group:g:{auto.id}", [a.id]), (f"group:g:{g.id}", [gr.id]),  # в порядке групп
                              ("group:gone", [gone.id]), ("group:direct", [d.id]), ("group:block", [b.id])]
    assert split("kind") == [sites, ("kind:group", [a.id, gr.id, gone.id]), ("kind:direct", [d.id]),
                             ("kind:block", [b.id])]
    auto.enabled, g.enabled = False, True  # правило выключенной группы — среди выключенных
    assert split("state") == [sites, ("state:on", [d.id, gone.id, b.id]), ("state:off", [a.id, gr.id])]
    assert split("none") == [sites, ("apps", [d.id, a.id, gr.id, gone.id, b.id])]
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
        c.add([a, b], {int(p[1:]): PortStats(up_bytes=u, down_bytes=d) for p, (u, d) in ports.items()})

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
    on = _rule_chip(Rule(processes=["a.exe"]), False)
    assert (on["off"], on["hint"], on["count"], on["exe"]) == (False, "", "", "")
    many = Rule(processes=["a.exe", "b.exe"], enabled=False)
    off = _rule_chip(many, False, "fate")
    assert off["off"] and off["hint"] == f"{T.groups.app_disabled.format(fate='fate')}\na.exe, b.exe"
    assert (off["name"], off["count"], off["exe"]) == ("a.exe", "2", "")
    a, b = _exe_chips(many, False)
    assert (a["name"], b["name"], a["count"]) == ("a.exe", "b.exe", "")
    assert a["key"] == b["key"] == many.id and (a["exe"], b["exe"]) == ("a.exe", "b.exe")
    assert a["stay"] == T.groups.drop_stay.format(n=1) and a["off"] and a["hint"] == ""
    assert _rule_chip(many, False)["hint"] == "a.exe, b.exe"  # fate "" — без подсказки
    named = _rule_chip(Rule(name="Moba", processes=["a.exe", "b.exe"]), False)
    assert (named["name"], named["count"]) == ("Moba", "2")


def test_apps_row():
    """Свёрнуто — чип на правило; раскрыто — один поток: exe правил нескольких exe на кусках подложки, за ними
    остальные; предел — по правилам целиком."""
    one, many, two = Rule(processes=["d.exe"]), Rule(processes=["a.exe", "b.exe", "c.exe"]), Rule(processes=["e.exe"])
    row = apps_row(Group("g"), [one, many, two], None, False)
    assert [c["name"] for c in row["chips"]] == ["d.exe", "a.exe"] and row["more"] == T.groups.more.format(n=1)
    flow = row["flow"]
    assert [(s["app"]["name"], s["framed"], s["first"], s["last"]) for s in flow] == [
        ("a.exe", True, True, False), ("b.exe", True, False, False), ("c.exe", True, False, True),
        ("d.exe", False, True, True), ("e.exe", False, True, True)]
    assert flow[0]["head"]["count"] == "3" and flow[0]["head"]["key"] == many.id and row["rest"] == ""
    big = Rule(processes=[f"{i}.exe" for i in range(11)])
    row = apps_row(Group("g"), [one, big, two], None, True)
    assert [s["app"]["name"] for s in row["flow"]] == [*big.processes, "d.exe"]
    assert row["rest"] == T.groups.apps_all.format(n=13)
    big.enabled = False
    rows = [apps_row(Group("g", enabled=on), [big], None, True, "fate")["flow"] for on in (True, False)]
    assert rows[0][-1]["note"] == T.groups.rule_off.format(fate="fate") and rows[1][-1]["note"] == ""  # выключенная
    assert rows[0][0]["head"]["hint"] == ""
    assert len(apps_row(Group("g"), [one, big, two], set(), True)["flow"]) == 13  # режим выбора — все


def test_off_fate():
    """Трафик выключенного правила — как у «Все остальные»: их работающая группа, иначе действие или on_port_down."""
    store = Store()
    g = Group("США", port=1, enabled=True)
    store.groups[:] = [g]
    up = {True}
    ctrl = SimpleNamespace(store=store, ports=SimpleNamespace(group_up=lambda x: x is g and True in up))
    store.rules.others.action = BLOCK
    assert off_fate(ctrl) == T.groups.off_block
    store.rules.others.action, store.rules.others.group_id = GROUP, g.id
    assert off_fate(ctrl) == T.groups.off_group.format(group="США")
    up.clear()
    store.settings.on_port_down = BLOCK
    assert off_fate(ctrl) == T.groups.off_block
    store.settings.on_port_down = "direct"
    assert off_fate(ctrl) == T.groups.off_direct
