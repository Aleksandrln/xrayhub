"""Потомки приложений правил: какому правилу достаётся имя exe потомка и сколько оно в нём держится; снимок процессов
Windows."""
import ctypes
import struct

from app.services import children
from app.services.children import Children, Spec, _inherit
from common import winapi
from common.processes import Node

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


def test_inherit():
    assert _inherit(SPECS, TREE) == {("steam", n): {(10, 10)} for n in ("game.exe", "helper.exe", "elevated.exe")}
    assert _inherit([Spec("steam", ("STEAM.EXE",), False)], TREE) == {}
    assert _inherit([Spec("steam", (STEAM,), True)], TREE).keys() == {
        ("steam", n) for n in ("game.exe", "helper.exe", "curl.exe", "sub.exe", "elevated.exe")}
    assert {n for _, n in _inherit([Spec("all", ("explorer.exe",), True)], TREE)} == {
        "steam.exe", "game.exe", "helper.exe", "curl.exe", "sub.exe", "elevated.exe", "other.exe"}
    path_rule = [Spec("el", ("C:\\x\\elevated.exe",), False), *SPECS]  # правило с путём: без пути не подходит
    assert ("steam", "elevated.exe") in _inherit(path_rule, TREE)


def test_children_poll(monkeypatch):
    tree = dict(TREE)
    monkeypatch.setattr(children.processes, "tree", lambda: dict(tree))
    monkeypatch.setattr(Children, "_poll", lambda self: None)
    ch = Children(lambda: None)
    inherited = {"steam": ["elevated.exe", "game.exe", "helper.exe"]}
    assert ch.update(SPECS) == {} and ch._step()
    assert ch.update(SPECS) == inherited and not ch._step()
    del tree[11], tree[12]                                   # игра вышла, steam работает — имя остаётся
    assert not ch._step()
    tree[11] = _node(10, "C:\\Games\\Game.exe", 40)
    del tree[10]                                             # steam вышел
    assert ch._step() and ch.update(SPECS) == {}
    tree.update({k: TREE[k] for k in (10, 11, 12)})
    ch._step()
    game = [Spec("game", ("game.exe",), True)]
    assert ch.update(game + SPECS) == {"game": ["helper.exe"], "steam": ["elevated.exe"]}  # своё правило — сразу
    assert ch.update([]) == {}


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
