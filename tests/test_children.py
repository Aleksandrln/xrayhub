"""Потомки приложений правил: какому правилу достаётся имя exe потомка и сколько оно в нём держится; снимок процессов
Windows."""
import ctypes
import re
import struct

from app.services import children
from app.services.children import BY_NAME, INHERITED, Children, Origin, Spec, _inherit
from common import processes, winapi
from common.processes import Node
from engine.singbox import rules

STEAM = "C:\\Apps\\Steam\\steam.exe"


def _node(ppid: int, path: str, started: float) -> Node:
    return Node(ppid, path.rsplit("\\", 1)[-1], path, started)


TREE = {
    1: _node(0, "C:\\Windows\\explorer.exe", 1),
    10: _node(1, STEAM, 10),
    11: _node(10, "C:\\Games\\Game.exe", 11),
    12: _node(11, "C:\\Games\\helper.exe", 12),   # внук — по правилу steam
    13: _node(10, "C:\\Tools\\curl.exe", 13),     # своё правило
    14: _node(13, "C:\\Tools\\sub.exe", 14),      # предок с правилом — curl, у него без дочерних
    15: _node(20, "C:\\x\\late.exe", 15),         # PID родителя занял процесс, запущенный позже
    16: Node(10, "elevated.exe", "", 16),         # путь не прочитать (права выше) — имя есть
    17: _node(10, STEAM, 17),                     # тот же exe — своё правило
    20: _node(1, "C:\\x\\other.exe", 30),
}
SPECS = [Spec("steam", ("steam.exe",), True), Spec("curl", ("curl.exe",), False)]


def _found(specs: list[Spec]) -> dict:
    return _inherit(specs, TREE)[0]


def test_inherit():
    assert _inherit(SPECS, TREE) == ({("steam", n): {(10, 10)} for n in ("game.exe", "helper.exe", "elevated.exe")},
                                     {(10, 10): SPECS[0], (13, 13): SPECS[1], (17, 17): SPECS[0]})
    assert _found([Spec("steam", ("STEAM.EXE",), False)]) == {}
    assert _found([Spec("steam", (STEAM,), True)]).keys() == {
        ("steam", n) for n in ("game.exe", "helper.exe", "curl.exe", "sub.exe", "elevated.exe")}
    assert {n for _, n in _found([Spec("all", ("explorer.exe",), True)])} == {
        "steam.exe", "game.exe", "helper.exe", "curl.exe", "sub.exe", "elevated.exe", "other.exe"}
    path_rule = [Spec("el", ("C:\\x\\elevated.exe",), False), *SPECS]  # правило с путём: без пути не подходит
    assert ("steam", "elevated.exe") in _found(path_rule)
    off = [*SPECS, Spec("off", ("game.exe",), False)]  # своё недействующее правило: game и его потомки — сами
    assert _found(off).keys() == {("steam", "elevated.exe")}


def test_lineage():
    """Предки от родителя вверх; на родителе, запущенном позже потомка, цепочка обрывается."""
    assert processes.lineage(TREE, 12) == ((11, 11), (10, 10), (1, 1))
    assert processes.lineage(TREE, 15) == () and processes.lineage(TREE, 99) == ()


def test_origin(monkeypatch):
    """Потомок предка с правилом — INHERITED; тот же exe, запущенный другим процессом, — BY_NAME, с правилом
    родителя, если у того children: имя есть в двух правилах, sing-box получил его в верхнем."""
    tree = {**TREE, 30: _node(20, "C:\\Other\\Game.exe", 31), 31: _node(13, "C:\\Tools\\game.exe", 32),
            40: _node(1, "C:\\Apps\\launcher.exe", 40), 41: _node(40, "C:\\Games\\Game.exe", 41)}
    ch, _, _ = _children(monkeypatch, tree)
    ch.update([*SPECS, Spec("launcher", ("launcher.exe",), True)], False, 2.0)
    by_name = Origin(BY_NAME)

    def origin(*proc):
        return ch.origins([proc])[0]

    assert origin("steam", "game.exe", processes.lineage(tree, 11)) == Origin(INHERITED)
    assert origin("steam", "helper.exe", processes.lineage(tree, 12)) == Origin(INHERITED)   # внук
    assert origin("steam", "game.exe", processes.lineage(tree, 30)) == by_name      # other.exe без правила
    assert origin("steam", "game.exe", processes.lineage(tree, 31)) == by_name      # curl: правило без children
    assert origin("steam", "game.exe", processes.lineage(tree, 41)) == Origin(BY_NAME, "launcher")
    assert origin("steam", "game.exe", ()) == Origin()                              # предки неизвестны
    assert origin("steam", "steam.exe", processes.lineage(tree, 17)) == Origin()    # не унаследованное имя
    assert ch.origins([("steam", "game.exe", processes.lineage(tree, i)) for i in (11, 30)]) == [Origin(INHERITED),
                                                                                                by_name]


def _children(monkeypatch, tree: dict) -> tuple[Children, list, list]:
    """Children без своего потока: опрос — _step; on_change и on_known копятся в списках."""
    monkeypatch.setattr(children.processes, "tree", lambda: dict(tree))
    monkeypatch.setattr(Children, "_poll", lambda self: None)
    changes, known = [], []
    return Children(lambda: changes.append(1), known.append, lambda *e: None), changes, known


def test_children_poll(monkeypatch):
    tree = dict(TREE)
    ch, _, known = _children(monkeypatch, tree)
    inherited = {"steam": ["elevated.exe", "game.exe", "helper.exe"]}
    assert ch.update(SPECS, False, 2.0) == inherited and not ch._step()   # дерева нет — читается сразу
    assert known == []                                               # задержка выключена — on_known не нужен
    del tree[11], tree[12]                                   # игра вышла, steam работает — имя остаётся
    assert not ch._step()
    tree[11] = _node(10, "C:\\Games\\Game.exe", 40)
    del tree[10]                                             # steam вышел
    assert ch._step() and ch.update(SPECS, False, 2.0) == {}
    tree.update({k: TREE[k] for k in (10, 11, 12)})
    ch._step()
    game = [Spec("game", ("game.exe",), True)]
    assert ch.update(game + SPECS, False, 2.0) == {"game": ["helper.exe"], "steam": ["elevated.exe"]}  # своё правило
    assert ch.update([], False, 2.0) == {}


def test_known_programs(monkeypatch):
    """Известные — запущенные и недавно завершившиеся, кроме потомков, ещё не переданных в правило."""
    tree = dict(TREE)
    clock = [1000.0]
    monkeypatch.setattr(children.time, "monotonic", lambda: clock[0])
    ch, _, known = _children(monkeypatch, tree)
    ch.update(SPECS, True, 2.0)
    assert known == [["curl.exe", "explorer.exe", "late.exe", "other.exe", "steam.exe", "sub.exe"]]
    del tree[20], tree[15]                                    # other.exe и late.exe вышли — пока известны
    ch._step()
    assert len(known) == 1
    clock[0] += children._KNOWN_FOR + 1
    ch._step()
    assert known[-1] == ["curl.exe", "elevated.exe", "explorer.exe", "game.exe", "helper.exe", "steam.exe", "sub.exe"]
    ch.update(SPECS, False, 2.0)
    assert known[-1] is None                                  # выключено — известна любая


def test_given_child_becomes_known(monkeypatch):
    """Потомок, переданный в правило, через _SETTLE известен: соединения не под условия правила — без отказа."""
    clock = [1000.0]
    monkeypatch.setattr(children.time, "monotonic", lambda: clock[0])
    ch, _, known = _children(monkeypatch, dict(TREE))
    ch.update(SPECS, True, 2.0)
    assert "game.exe" not in known[-1]
    clock[0] += children._SETTLE
    ch._step()
    assert {"game.exe", "helper.exe", "elevated.exe"} <= set(known[-1])


def test_same_tree_skips_work(monkeypatch):
    """Процессы те же (tree отдаёт прежний объект) — опрос ничего не считает, пока не подошёл срок _SETTLE."""
    clock, tree = [1000.0], dict(TREE)
    monkeypatch.setattr(children.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(children.processes, "tree", lambda: tree)
    monkeypatch.setattr(Children, "_poll", lambda self: None)
    ch = Children(lambda: None, lambda names: None, lambda *e: None)
    ch.update(SPECS, True, 2.0)
    calls = []
    monkeypatch.setattr(ch, "_send_known", lambda: calls.append(1))
    ch._step()
    assert calls == []
    clock[0] += children._SETTLE
    ch._step()
    assert calls == [1]


def test_known_names_regex():
    """Имя — после начала, разделителя пути или «:» (процесс System в Windows — «:System»)."""
    pat = re.compile(rules.names_rule(["system", "a.exe"])["process_path_regex"][0])
    assert all(pat.search(p) for p in (":System", "C:\\x\\A.exe", "/usr/bin/a.exe", "a.exe"))
    assert not any(pat.search(p) for p in ("C:\\x\\ba.exe", "subsystem"))


def test_poll_failure_keeps_known(monkeypatch):
    """Сбой опроса: известные не меняются (новые программы без сети), ошибка — один раз, опрос продолжается."""
    poll = Children._poll
    ch, _, known = _children(monkeypatch, dict(TREE))
    events = []
    ch._post_event = lambda *e: events.append(e)
    ch.update(SPECS, True, 2.0)
    monkeypatch.setattr(children.processes, "tree", lambda: 1 / 0)
    waits = []
    monkeypatch.setattr(ch._wake, "wait", lambda t: waits.append(t) if len(waits) < 3 else ch.close())
    poll(ch)
    assert len(known) == 1 and len(events) == 1 and len(waits) == 3


def test_process_entries():
    """SYSTEM_PROCESS_INFORMATION x64: смещение следующей записи, время запуска, имя (UNICODE_STRING с указателем
    в тот же буфер), pid и родитель; у последней записи смещение 0."""
    entry, names = 256, ["", "Steam.exe"]
    buf = ctypes.create_string_buffer(entry * len(names))
    base = ctypes.addressof(buf)
    for i, name in enumerate(names):
        off, raw = i * entry, name.encode("utf-16-le")
        struct.pack_into("<I", buf, off, entry if i < len(names) - 1 else 0)
        struct.pack_into("<q", buf, off + 32, 1000 + i)
        struct.pack_into("<HH4xQ", buf, off + 56, len(raw), len(raw), base + off + 128 if raw else 0)
        struct.pack_into("<QQ", buf, off + 80, i * 4, i)
        buf[off + 128:off + 128 + len(raw)] = raw
    assert winapi._process_entries(buf.raw, base) == [(0, 0, "", 1000), (4, 1, "Steam.exe", 1001)]
