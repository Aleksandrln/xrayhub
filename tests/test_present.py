"""gui/present.py и подписи карточек групп и правил."""
from __future__ import annotations

import time
from types import SimpleNamespace

from app.services.conns import Conn
from app.state.groups import GroupList
from app.state.models import GROUP, Group, Rule, SubInfo
from app.state.store import Store
from common.parser.models import Server
from common.texts import T
from engine.routing.plan import BLOCK
from engine.status import GroupStats
from gui.kit.theme import MUTED, RED, YELLOW
from gui.pages.groups import counters
from gui.pages.groups.shared import _exe_chips, _rule_chip, apps_row
from gui.pages.rules import RulesPage
from gui.present import CORES, action_name, conn_out, conn_rule, exe_name, off_fate, rule_speeds, rule_target, \
    rule_title, sub_usage


def test_rule_speeds():
    items = [Conn(1, "group", "g", "a"), Conn(2, "direct", rule="a"), Conn(3, "group", "g", "b"),
             Conn(4, "direct", reason="protect"),          # ядра XrayHub
             Conn(5, "group", "g", "b")]                   # скорости нет
    speeds = {i: SimpleNamespace(down=float(i)) for i in range(1, 5)}
    assert rule_speeds(SimpleNamespace(conns=SimpleNamespace(items=items, speeds=speeds))) == {"a": 3.0, "b": 3.0}


def test_conn_target():
    """Выход соединения — куда оно идёт на самом деле, а не нынешняя цель правила."""
    ctrl = SimpleNamespace(store=SimpleNamespace(groups=GroupList([Group("Сервер", id="g")])))
    assert [conn_out(ctrl, c) for c in (Conn(1, "group", "g"), Conn(2, "group", "gone"), Conn(3, BLOCK),
                                        Conn(4, "direct"))] == ["Сервер", "", T.rules.block, T.rules.direct]
    assert [conn_rule(c) for c in (Conn(1, "direct", reason="protect"), Conn(2, BLOCK, rule="r"))] == [CORES, "r"]


def test_rule_on():
    """Правило действует: включено и его группа не выключена; группы нет — действует (on_port_down)."""
    on, off = Group("on", enabled=True), Group("off", enabled=False)
    store = Store()
    store.groups[:] = [on, off]
    assert not store.rule_on(Rule(action=GROUP, group_id=off.id))
    assert store.rule_on(Rule(action=GROUP, group_id=on.id))
    assert not store.rule_on(Rule(action=GROUP, group_id=on.id, enabled=False))
    assert store.rule_on(Rule(action=GROUP, group_id="gone"))
    assert store.rule_on(Rule(action=BLOCK, group_id=off.id))


def test_counters_volume():
    """Объём за интервал — к группе по её id; сброс группы не меняет общий объём, сброс всех — обнуляет."""
    a, b = Group("a", id="a"), Group("b", id="b")
    c = counters.Counters()

    def tick(**groups):
        c.add([a, b], {g: GroupStats(up_bytes=u, down_bytes=d) for g, (u, d) in groups.items()})

    tick(a=(10, 100), b=(1, 10), gone=(500, 500))
    assert c.volume == {a.id: (10, 100), b.id: (1, 10)} and c.total == (11, 110)
    tick(a=(10, 20))
    assert c.volume[a.id] == (20, 120) and c.total == (21, 130)
    c.reset(a.id)
    tick(a=(1, 0))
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
    a, b = _exe_chips(many, set())
    assert (a["name"], b["name"], a["count"]) == ("a.exe", "b.exe", "")
    assert a["key"] == b["key"] == many.id and (a["exe"], b["exe"]) == ("a.exe", "b.exe")
    assert a["stay"] == T.groups.drop_stay.format(n=1) and a["off"] and a["hint"] == ""
    assert _rule_chip(many, False)["hint"] == "a.exe, b.exe"  # fate "" — без подсказки
    named = _rule_chip(Rule(name="Moba", processes=["a.exe", "b.exe"]), False)
    assert (named["name"], named["count"]) == ("Moba", "2")


def test_folder_names():
    """Папка — имя с разделителем, корень диска — весь путь; в подсказке чипа — полный путь."""
    assert [exe_name(p) for p in ("D:\\Games\\", "D:\\", "/opt/games/", "D:\\Games\\x.exe", "")] == [
        "Games\\", "D:\\", "games/", "x.exe", ""]
    one, two = Rule(processes=["D:\\Games\\"]), Rule(processes=["x.exe", "D:\\Games\\"])
    assert rule_title(two) == "x.exe, Games\\"
    assert [(c["name"], c["hint"]) for c in (_rule_chip(one, False), _rule_chip(two, False))] == [
        ("Games\\", "D:\\Games\\"), ("x.exe", "x.exe, D:\\Games\\")]
    assert [c["hint"] for c in _exe_chips(two, set())] == ["", "D:\\Games\\"]
    bare = _rule_chip(Rule(processes=["D:\\Games"]), False)
    assert (bare["name"], bare["hint"]) == ("Games", "D:\\Games")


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
    chips = [apps_row(Group("g", enabled=on), [one], None, False)["chips"][0]["off"] for on in (True, False)]
    assert chips == [False, True] and all(s["app"]["off"] for s in rows[1])  # выключенная группа — все серые
    assert len(apps_row(Group("g"), [one, big, two], set(), True)["flow"]) == 13  # режим выбора — все
    flow = apps_row(Group("g"), [one, many], {(many.id, "a.exe"), (one.id, "d.exe")}, False)["flow"]
    assert [s["app"]["checked"] for s in flow] == [True, False, False, True]      # exe правила — по одному
    assert not flow[0]["head"]["checked"]


def test_off_fate():
    """Трафик выключенного правила — как у «Все остальные»: их работающая группа, иначе действие или on_port_down."""
    store = Store()
    g = Group("США", port=1, enabled=True)
    store.groups[:] = [g]
    up = {True}
    ctrl = SimpleNamespace(store=store, ports=SimpleNamespace(route_up=lambda x: x is g and True in up))
    store.rules.others.action = BLOCK
    assert off_fate(ctrl) == T.groups.off_block
    store.rules.others.action, store.rules.others.group_id = GROUP, g.id
    assert off_fate(ctrl) == T.groups.off_group.format(group="США")
    up.clear()
    store.settings.on_port_down = BLOCK
    assert off_fate(ctrl) == T.groups.off_block
    store.settings.on_port_down = "direct"
    assert off_fate(ctrl) == T.groups.off_direct


def test_rule_target_off_group():
    """Выключенная группа: правило пропускается — трафик как у «Все остальные» (off_fate); сами «Все остальные»
    через неё и группа, сервер которой не поднялся, — on_port_down."""
    store = Store()
    g = Group("США", port=1, enabled=False)
    store.groups[:] = [g]
    store.settings.on_port_down = BLOCK
    ctrl = SimpleNamespace(store=store, ports=SimpleNamespace(route_up=lambda x: False))
    others, rule = store.rules.others, Rule(processes=["a.exe"], action=GROUP, group_id=g.id)
    others.action, others.group_id = GROUP, g.id

    def detail(r: Rule) -> str:
        return rule_target(ctrl, r)["detail"].rsplit(" · ", 1)[-1]

    assert detail(rule) == off_fate(ctrl) and detail(others) == action_name(BLOCK)
    g.enabled = True
    assert detail(rule) == detail(others) == action_name(BLOCK)


def test_rule_menu_merge():
    """«Сгруппировать с»: сверху — какие правила группируются, ниже — только подходящие."""
    store = Store()
    page = SimpleNamespace(_win=SimpleNamespace(ctrl=SimpleNamespace(store=store)), _on_merge=None)

    def menu(*rules: Rule, at: int = 0) -> list:
        store.rules[:] = [Rule(processes=["me.exe"]), *rules]
        return [x if x == "-" or isinstance(x, tuple) else (x.text, x.hint, x.disabled)
                for x in RulesPage._merge_items(page, store.rules[at].id)]

    fit, many = Rule(processes=["a.exe"]), Rule(processes=["b.exe", "c.exe"])
    alien = [Rule(processes=["d.exe"], children=False), Rule(processes=["e.exe"], enabled=False),
             Rule(processes=["x.exe"], action=BLOCK)]
    hint = (T.rules.merge_hint,)
    assert menu(Rule(ports=[443])) == menu(fit, Rule(ports=[443]), at=2) == []
    assert menu(*alien) == [hint, (T.rules.merge_none, "", True)]
    assert menu(fit, *alien) == [hint, ("a.exe", "", False)]
    assert menu(fit, many, *alien) == [hint, (T.rules.merge_all.format(n=2), "", False), "-", ("a.exe", "", False),
                                       ("b.exe, c.exe", "2", False)]


def test_rule_menu_group_item():
    """Меню правила: пустой группе — выбор сервера, выключенной — включение (серое без рабочего сервера)."""
    store = Store()
    server = Server("США", "vless", "h", 1, "raw")
    store.catalog.add_manual([server])
    g = Group("a", port=1, enabled=False)
    store.groups[:] = [g]
    page = SimpleNamespace(_win=SimpleNamespace(ctrl=SimpleNamespace(store=store)))
    rule = Rule(processes=["a.exe"], action=GROUP, group_id=g.id)
    assert RulesPage._group_item(page, Rule(action=BLOCK)) is None
    assert RulesPage._group_item(page, rule).text == T.rules.group_pick
    g.free, g.working = store.catalog.ref(server), server.id
    item = RulesPage._group_item(page, rule)
    assert item.text == T.rules.group_on and not item.disabled
    g.working = "gone"
    assert RulesPage._group_item(page, rule).disabled
    g.working, g.enabled = server.id, True
    assert RulesPage._group_item(page, rule) is None


def test_sub_usage():
    gb, day = 1 << 30, 86400
    assert sub_usage(SubInfo(used=5 * gb)) == ("", MUTED)                      # без лимита
    assert sub_usage(SubInfo(42 * gb, 100 * gb)) == ("42 из 100 ГБ", MUTED)
    assert sub_usage(SubInfo(95 * gb, 100 * gb))[1] == YELLOW and sub_usage(SubInfo(gb, gb))[1] == RED
    now = time.time()
    date = time.strftime("%d.%m.%Y", time.localtime(now + 2 * day))
    assert sub_usage(SubInfo(gb, 100 * gb, now + 2 * day)) == (f"1 из 100 ГБ · до {date}", YELLOW)
    assert sub_usage(SubInfo(expire=now + 30 * day))[1] == MUTED
    text, tone = sub_usage(SubInfo(95 * gb, 100 * gb, now - day))
    assert "закончилась" in text and tone == RED
