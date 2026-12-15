"""Потомки приложений правил: какому правилу достаётся путь exe потомка и сколько он в нём держится."""
from app.services import children
from app.services.children import Children, Spec, _inherit
from common.processes import Node

STEAM, GAME, HELPER = "C:\\Apps\\Steam\\steam.exe", "C:\\Games\\game.exe", "C:\\Games\\helper.exe"
CURL, SUB = "C:\\Tools\\curl.exe", "C:\\Tools\\sub.exe"
TREE = {
    1: Node(0, "C:\\Windows\\explorer.exe", 1),
    10: Node(1, STEAM, 10),
    11: Node(10, GAME, 11),
    12: Node(11, HELPER, 12),     # внук — по правилу steam
    13: Node(10, CURL, 13),       # своё правило
    14: Node(13, SUB, 14),        # предок с правилом — curl, у него без дочерних
    15: Node(20, "C:\\x\\late.exe", 15),   # PID родителя занял процесс, запущенный позже
    16: Node(10, "", 16),         # нет доступа
    17: Node(10, STEAM, 17),      # тот же exe — своё правило
    20: Node(1, "C:\\x\\other.exe", 30),
}
SPECS = [Spec("steam", ("steam.exe",), True), Spec("curl", ("curl.exe",), False)]


def test_inherit():
    assert _inherit(SPECS, TREE) == {("steam", GAME): {(10, 10)}, ("steam", HELPER): {(10, 10)}}
    assert _inherit([Spec("steam", ("STEAM.EXE",), False)], TREE) == {}
    assert _inherit([Spec("all", ("C:\\Windows\\explorer.exe",), True)], TREE).keys() == {
        ("all", p) for p in (STEAM, GAME, HELPER, CURL, SUB, "C:\\x\\other.exe")}


def test_children_poll(monkeypatch):
    tree = dict(TREE)
    monkeypatch.setattr(children.processes, "tree", lambda: tree)
    monkeypatch.setattr(Children, "_poll", lambda self: None)
    ch = Children(lambda: None)
    assert ch.update(SPECS) == {} and ch._step()
    assert ch.update(SPECS) == {"steam": [GAME, HELPER]} and not ch._step()
    del tree[11], tree[12]                                   # игра вышла, steam работает — путь остаётся
    assert not ch._step()
    tree[11] = Node(10, GAME, 40)
    del tree[10]                                             # steam вышел
    assert ch._step() and ch.update(SPECS) == {}
    tree[10], tree[12] = TREE[10], TREE[12]
    tree[11] = TREE[11]
    ch._step()
    game = [Spec("game", ("game.exe",), True)]
    assert ch.update(game + SPECS) == {"game": [HELPER]}      # своё правило — сразу, без опроса
    assert ch.update([]) == {}
