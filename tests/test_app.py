"""Controller без ядра: добавление подписок из вставленного текста, группы, набор портов для ядра."""
import json
import threading
from email.message import Message
from types import SimpleNamespace

from app import ports, tun
from app.conns import _Traffic, _Totals
from app.controller import Controller
from app.models import PORT, Binding, Group, Member, Rule, Subscription
from app.store import MANUAL, Store
from app.subs import _parse_answer
from common.parser.parse import parse_text
from common.runtime import exes
from common.threads import ThreadPool
from engine.core import State, Status
from engine.singconf import BLOCK, DIRECT


def _ctrl(tmp_path, monkeypatch) -> Controller:
    monkeypatch.setattr(Controller, "refresh", lambda self, sub_id: None)
    return Controller(Store(tmp_path / "state.json"))


def test_add_manual_subscriptions(tmp_path, monkeypatch):
    c = _ctrl(tmp_path, monkeypatch)
    text = ("happ://add/https://a.example.ru/aw_Bun\n"
            "https://a.example.ru/aw_Bun\n"                 # та же подписка без happ://add/
            "https://a.example.ru/sub/8Waj/\n"
            "trojan://pass@h.com:443#tr\n")
    assert c.add_manual(text) == 3
    assert [(s.name, s.url) for s in c.store.subscriptions] == [
        ("a.example.ru", "https://a.example.ru/aw_Bun"),
        ("a.example.ru (2)", "https://a.example.ru/sub/8Waj/")]
    assert [s.name for s in c.store.servers["manual"]] == ["tr"]
    assert c.add_manual(text) == 0


def test_collapsed_persists(tmp_path, monkeypatch):
    c = _ctrl(tmp_path, monkeypatch)
    c.add_subscription(Subscription("a", "https://a.example.ru/1"))
    c.add_subscription(Subscription("b", "https://a.example.ru/2"))
    a, b = (s.id for s in c.store.subscriptions)
    c.set_collapsed(a, True)
    c.set_collapsed(b, True)
    c.set_collapsed(b, False)
    s = Store(tmp_path / "state.json")
    s.load()
    assert s.collapsed == {a}
    c.remove_subscription(a)
    assert c.store.collapsed == set()


def test_sync_reuses_unchanged_fragments(tmp_path, monkeypatch):
    c = _ctrl(tmp_path, monkeypatch)
    c.add_manual("trojan://pass@h.com:443#a\ntrojan://pass@h.com:444#b\n")
    a, b = c.store.servers[MANUAL]
    monkeypatch.setattr(exes, "check_xray", lambda path: (True, ""))
    applied = []
    c.ports.core, c.ports.status = SimpleNamespace(apply=applied.append), Status(State.RUNNING)
    ga, gb = Group("a", [Member(MANUAL)], a.id, a.name), Group("b", [Member(MANUAL)], a.id, a.name)
    c.store.groups = [ga, gb]
    c.store.bindings = [Binding(1080, ga.id, True), Binding(1081, gb.id, True)]
    c._sync()
    gb.server_id = b.id
    c._sync()
    first, second = applied
    assert second[1080] is first[1080]
    assert second[1081] is not first[1081] and second[1081].outbounds != first[1081].outbounds
    c.store.bindings[0].enabled = False
    c._sync()
    assert list(applied[-1]) == [1081] and applied[-1][1081] is second[1081]


def test_subscription_headers():
    assert Subscription("s", "https://x", "UA/1").headers == {"User-Agent": "UA/1", "Accept": "*/*"}
    h = Subscription("s", "https://x", "UA/1", hwid="abc").headers
    assert h["x-hwid"] == "abc" and {"x-device-os", "x-ver-os", "x-device-model"} <= h.keys()


def test_parse_subscription_refusal():
    stub = "vless://00000000-0000-0000-0000-000000000000@0.0.0.0:1?type=tcp#Stub\n"
    h = Message()
    assert _parse_answer(stub, h).refusal == ""
    h["X-Hwid-Not-Supported"] = "true"                      # регистр заголовков не важен
    a = _parse_answer(stub, h)
    assert a.refusal == "x-hwid-not-supported" and len(a.servers) == 1 and not a.errors
    h["x-hwid-max-devices-reached"] = "true"
    assert _parse_answer(stub, h).refusal == "x-hwid-max-devices-reached"


def _routing_ctrl(tmp_path, monkeypatch):
    c = _ctrl(tmp_path, monkeypatch)
    c.add_manual("trojan://pass@h.com:443#a\n")
    (srv,) = c.store.servers[MANUAL]
    g = Group("g", [Member(MANUAL)], srv.id, srv.name)
    b = Binding(10808, g.id, True)
    c.store.groups, c.store.bindings = [g], [b]
    c.store.settings.routing_enabled = True
    c.store.settings.xray_path, c.store.settings.singbox_path = "/opt/core/xray", "/opt/core/sing-box"
    monkeypatch.setattr(tun.winapi, "processes", lambda: [])
    monkeypatch.setattr(exes, "check_singbox", lambda path: (True, "sing-box 1.14.2"))
    monkeypatch.setattr(ThreadPool, "submit", lambda self, fn, *args: fn(*args))
    applied = []
    c.tun._router = SimpleNamespace(apply=applied.append, stop=lambda: None, close=lambda: None, api=None)
    return c, b, applied


def test_rule_target_follows_port_state(tmp_path, monkeypatch):
    c, b, applied = _routing_ctrl(tmp_path, monkeypatch)
    c.save_rule(Rule("claude", ["claude.exe"], action=PORT, port_id=b.id, on_port_down=DIRECT))
    c.save_rule(Rule("torrent", ["qbittorrent.exe"], action=BLOCK))
    c.save_rule(Rule("off", ["x.exe"], enabled=False))
    rules = applied[-1]["route"]["rules"]
    assert [r.get("outbound", r["action"]) for r in rules[3:]] == [DIRECT, "reject"]   # порт не поднят
    assert {"(?i)(^|[\\\\/])xray$", "(?i)(^|[\\\\/])sing\\-box$"} <= set(rules[2]["process_path_regex"])

    c.ports._ports[10808] = ports._Port(("", "", ""), None)                            # порт передан ядру
    c._sync_routing()
    assert [r.get("outbound", r["action"]) for r in applied[-1]["route"]["rules"][3:]] == ["port-10808", "reject"]
    c.ports.errors[10808] = "порт занят другой программой"
    c._sync_routing()
    assert applied[-1]["route"]["rules"][3]["outbound"] == DIRECT

    c.remove_binding(b.id)
    assert applied[-1]["route"]["rules"][3]["outbound"] == DIRECT


def test_routing_off(tmp_path, monkeypatch):
    c, _, applied = _routing_ctrl(tmp_path, monkeypatch)
    c.set_routing(False)
    assert applied[-1] is None
    monkeypatch.setattr(exes, "check_singbox", lambda path: (False, "Не найден sing-box.exe"))
    c.set_routing(True)
    assert applied[-1] is None and c.tun.status == Status(State.FAILED, "Не найден sing-box.exe")


def test_rules_order_duplicate_check(tmp_path, monkeypatch):
    c, b, _ = _routing_ctrl(tmp_path, monkeypatch)
    for name in "abc":
        c.save_rule(Rule(name, [f"{name}.exe"]))
    a = c.store.rules[0]
    c.move_rule(a.id, 1)
    c.move_rule(a.id, 5)
    assert [r.name for r in c.store.rules] == ["b", "c", "a"]
    dup = c.duplicate_rule(c.store.rules[0].id)
    assert [r.name for r in c.store.rules] == ["b", "b", "c", "a"] and dup.id != c.store.rules[0].id
    dup.processes.append("z.exe")
    assert c.store.rules[0].processes == ["b.exe"]

    assert c.check_rule(Rule(ports=[443, "8000-9000"], ip_cidr=["10.0.0.0/8"])) == ""
    assert "порт" in c.check_rule(Rule(ports=["99999"]))
    assert "IP" in c.check_rule(Rule(ip_cidr=["example.com"]))
    assert c.check_rule(Rule(action=PORT, port_id="nope")) == "выберите порт"
    assert c.check_rule(Rule(action=PORT, port_id=b.id)) == ""

    s = Store(tmp_path / "state.json")
    s.load()
    assert [r.name for r in s.rules] == ["b", "b", "c", "a"]


def test_traffic_speed():
    assert _Totals(12.0, 3000, 500).speed(_Totals(10.0, 1000, 700)) == _Traffic(1000.0, 0.0)   # счётчик сброшен


def test_store_save_concurrent(tmp_path):
    """Загрузки подписок сохраняют store из нескольких потоков, GUI — из своего."""
    s = Store(tmp_path / "state.json")
    s.subscriptions = [Subscription(f"s{i}", f"https://a.example.ru/{i}") for i in range(200)]
    errors = []

    def work():
        try:
            for i in range(30):
                s.servers[f"x{threading.get_ident()}-{i}"] = []
                s.collapsed.add(f"{threading.get_ident()}-{i}")
                s.save()
        except Exception as e:  # noqa: BLE001 — ошибка потока проверяется ниже
            errors.append(e)
    threads = [threading.Thread(target=work) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    loaded = Store(s.path)
    loaded.load()
    assert len(loaded.subscriptions) == 200


def test_groups(tmp_path, monkeypatch):
    c = _ctrl(tmp_path, monkeypatch)
    c.add_subscription(Subscription("s", "https://a.example.ru/1"))
    sub = c.store.subscriptions[0]
    c.add_manual("trojan://pass@h.com:443#a\ntrojan://pass@h.com:444#b\n")
    c.store.set_servers(sub.id, parse_text("trojan://p@x.com:443#x\ntrojan://p@x.com:444#y\n")[0])
    a, b = c.store.servers[MANUAL]
    x, y = c.store.servers[sub.id]
    monkeypatch.setattr(ThreadPool, "submit", lambda self, fn, *args: None)   # без ядра

    g = c.group_from(sub.id, y)
    assert (g.name, c.store.resolve(g)) == ("s", y)
    (port,) = c.store.bindings_of(g.id)
    assert port.enabled and c.server_of(port) == y
    assert c.group_from(sub.id).name == "s (2)"
    assert c.store.selected_group().name == "s (2)"            # новая группа становится выбранной
    c.select_group(g.id)
    assert c.store.selected_group() == g

    c.choose(g.id, a)                                          # сервера нет в группе — добавляется
    assert [s.name for s in c.store.servers_of(g)] == ["x", "y", "a"] and c.store.resolve(g) == a
    assert c.store.member_of(g, a) == g.members[1] and c.store.pick(g, g.members[1]) == a
    assert c.store.pick(g, g.members[0]) == y                  # подписка помнит свой последний выбранный
    c.add_to_group(g.id, x)                                    # уже есть через подписку
    c.add_to_group(g.id, b)
    assert len(g.members) == 3
    c.remove_from_group(g.id, b)
    c.remove_from_group(g.id, x)                               # входит подпиской — не убирается
    assert [s.name for s in c.store.servers_of(g)] == ["x", "y", "a"]

    c.update_group(g.id, "  новое ", [MANUAL])                 # a теперь входит через «ручные» целиком
    assert g.name == "новое" and g.members == [Member(MANUAL)]
    assert c.store.resolve(g) == a

    c.set_group_enabled(g.id, False)
    assert not port.enabled
    c.remove_subscription(sub.id)                              # вторая группа — только из подписки
    assert [x.name for x in c.store.groups] == ["новое"] and [b.group_id for b in c.store.bindings] == [g.id]
    c.remove_group(g.id)
    assert not c.store.groups and not c.store.bindings and c.store.selected_group() is None


def test_old_bindings_become_groups(tmp_path):
    srv = parse_text("trojan://pass@h.com:443#a\n")[0][0]
    state = {"subscriptions": [{"name": "sub", "url": "https://x/1", "id": "s1"}],
             "servers": {"s1": [srv.to_dict()]},
             "bindings": [{"port": 1080, "sub_id": "s1", "server_id": srv.id, "server_name": "a", "enabled": True,
                           "id": "b1"},
                          {"port": 1081, "sub_id": "s1", "server_id": "", "server_name": "", "enabled": False,
                           "id": "b2"}]}
    path = tmp_path / "state.json"
    path.write_text(json.dumps(state), "utf-8")
    s = Store(path)
    s.load()
    assert [(g.name, g.members, g.server_id) for g in s.groups] == [("sub", [Member("s1")], srv.id),
                                                                    ("sub (2)", [Member("s1")], "")]
    assert [(b.port, b.group_id, b.enabled, b.id) for b in s.bindings] == [
        (1080, s.groups[0].id, True, "b1"), (1081, s.groups[1].id, False, "b2")]
    s.save()
    again = Store(path)
    again.load()
    assert again.groups == s.groups and again.bindings == s.bindings
