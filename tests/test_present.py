from __future__ import annotations

from types import SimpleNamespace

from app.controller import Controller
from app.state.models import AUTO_GROUP, GROUP, Group, Rule, Settings
from app.state.store import Store
from engine.singconf import BLOCK
from gui.pages.rules import _rule_sections
from gui.present import rule_speeds


def test_rule_speeds_first_enabled_match():
    off = Rule(processes=["tool.exe"], enabled=False)
    by_name = Rule(processes=["TOOL.EXE"])
    by_path = Rule(processes=["c:\\apps\\other.exe"])
    late = Rule(processes=["tool.exe"])
    items = [{"id": "1", "metadata": {"processPath": "C:\\Apps\\tool.exe"}},
             {"id": "2", "metadata": {"processPath": "C:\\Apps\\tool.exe"}},
             {"id": "3", "metadata": {"processPath": "C:\\Apps\\Other.exe"}},
             {"id": "4", "metadata": {"processPath": "D:\\other.exe"}},      # имя совпало, путь — нет
             {"id": "5", "metadata": {"processPath": "C:\\Apps\\tool.exe"}}]  # скорости нет
    speeds = {str(i): SimpleNamespace(down=float(i)) for i in range(1, 5)}
    ctrl = SimpleNamespace(store=SimpleNamespace(rules=[off, by_name, by_path, late], settings=Settings()),
                           conns=SimpleNamespace(items=items, speeds=speeds))
    assert rule_speeds(ctrl) == {by_name.id: 3.0, by_path.id: 3.0}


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
