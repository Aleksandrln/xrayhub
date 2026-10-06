from __future__ import annotations

from types import SimpleNamespace

from app.state.models import Rule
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
    ctrl = SimpleNamespace(store=SimpleNamespace(rules=[off, by_name, by_path, late]),
                           conns=SimpleNamespace(items=items, speeds=speeds))
    assert rule_speeds(ctrl) == {by_name.id: 3.0, by_path.id: 3.0}
