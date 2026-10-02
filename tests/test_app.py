"""Controller без ядра: добавление подписок из вставленного текста, группы, набор портов для ядра."""
import json
import threading
from email.message import Message
from types import SimpleNamespace

from app import ports, tun
from app.conns import _Traffic, _Totals
from app.controller import Controller
from app.models import GROUP, Group, Member, Rule, Settings, Subscription
from app.store import MANUAL, MANUAL_NAME, Store
from common import loopback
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
    ga = Group("a", [Member(MANUAL)], a.id, a.name, 1080, True)
    gb = Group("b", [Member(MANUAL)], a.id, a.name, 1081, True)
    c.store.groups = [ga, gb]
    c._sync()
    gb.server_id = b.id
    c._sync()
    first, second = applied
    assert second[1080] is first[1080]
    assert second[1081] is not first[1081] and second[1081].outbounds != first[1081].outbounds
    ga.enabled = False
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
    g = Group("g", [Member(MANUAL)], srv.id, srv.name, 10808, True)
    c.store.groups = [g]
    c.store.settings.routing_enabled = True
    c.store.settings.xray_path, c.store.settings.singbox_path = "/opt/core/xray", "/opt/core/sing-box"
    monkeypatch.setattr(tun.winapi, "processes", lambda: [])
    monkeypatch.setattr(exes, "check_singbox", lambda path: (True, "sing-box 1.14.2"))
    monkeypatch.setattr(ThreadPool, "submit", lambda self, fn, *args: fn(*args))
    applied = []
    c.tun._router = SimpleNamespace(apply=applied.append, stop=lambda: None, close=lambda: None, api=None)
    return c, g, applied


def test_rule_target_follows_port_state(tmp_path, monkeypatch):
    c, g, applied = _routing_ctrl(tmp_path, monkeypatch)
    c.save_rule(Rule("claude", ["claude.exe"], action=GROUP, group_id=g.id, on_port_down=DIRECT))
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

    del c.ports.errors[10808]
    c.update_group(g.id, g.name, [MANUAL], 0)                                           # порт снят
    assert not g.enabled and applied[-1]["route"]["rules"][3]["outbound"] == DIRECT
    c.remove_group(g.id)
    assert applied[-1]["route"]["rules"][3]["outbound"] == DIRECT


def test_routing_off(tmp_path, monkeypatch):
    c, _, applied = _routing_ctrl(tmp_path, monkeypatch)
    c.set_routing(False)
    assert applied[-1] is None
    monkeypatch.setattr(exes, "check_singbox", lambda path: (False, "Не найден sing-box.exe"))
    c.set_routing(True)
    assert applied[-1] is None and c.tun.status == Status(State.FAILED, "Не найден sing-box.exe")


def test_rules_order_duplicate_check(tmp_path, monkeypatch):
    c, g, _ = _routing_ctrl(tmp_path, monkeypatch)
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
    assert c.check_rule(Rule(action=GROUP, group_id="nope")) == "выберите группу"
    assert c.check_rule(Rule(action=GROUP, group_id=g.id)) == ""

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
    monkeypatch.setattr(loopback, "port_free", lambda port: port != 10809)    # 10809 занят другой программой

    g = c.group_from(sub.id, y)
    assert (g.name, c.store.resolve(g), g.port, g.enabled) == ("s", y, 0, False)   # новая группа без порта
    c.choose(g.id, x)                                          # клик по серверу порт не назначает
    assert (c.store.resolve(g), g.port, g.enabled) == (x, 0, False)
    c.set_group_enabled(g.id, True)                            # включение назначает первый свободный порт
    assert (g.port, g.enabled) == (10808, True)
    g2 = c.group_from(sub.id)
    assert g2.name == "s (2)" and c.store.selected_group() == g2   # новая группа становится выбранной
    c.choose(g2.id, x, start=True)                             # кнопка питания карточки
    assert (g2.port, g2.enabled, c.store.resolve(g2)) == (10810, True, x)   # сервер рабочий в обеих группах
    c.select_group(g.id)
    assert c.store.selected_group() == g

    c.choose(g.id, a)                                          # сервера нет в группе — добавляется
    assert [s.name for s in c.store.servers_of(g)] == ["x", "y", "a"] and c.store.resolve(g) == a
    assert c.store.member_of(g, a) == g.members[1] and c.store.pick(g, g.members[1]) == a
    assert c.store.pick(g, g.members[0]) == x                  # подписка помнит свой последний выбранный
    c.add_to_group(g.id, x)                                    # уже есть через подписку
    c.add_to_group(g.id, b)
    assert len(g.members) == 3
    c.remove_from_group(g.id, b)
    c.remove_from_group(g.id, x)                               # входит подпиской — не убирается
    assert [s.name for s in c.store.servers_of(g)] == ["x", "y", "a"]

    assert c.update_group(g.id, "  новое ", [MANUAL], 10810) == "порт 10810 уже у группы «s (2)»"
    assert c.update_group(g.id, "x", [MANUAL], 70000) == "порт должен быть от 1 до 65535"
    assert g.name == "s"                                       # ошибка — ничего не меняется
    assert c.update_group(g.id, "  новое ", [MANUAL], 2000) == ""   # a теперь входит через «ручные» целиком
    assert (g.name, g.members, g.port, g.enabled) == ("новое", [Member(MANUAL)], 2000, True)
    assert c.store.resolve(g) == a
    c.update_group(g.id, "новое", [MANUAL], 0)                 # пустое поле снимает порт
    assert (g.port, g.enabled) == (0, False)

    c.set_all(True)                                            # группы без порта не включаются
    assert (g.enabled, g2.enabled) == (False, True)
    c.set_group_enabled(g2.id, False)
    assert not g2.enabled and g2.port == 10810
    c.release_port(g2.id)                                      # «Отвязать»: порт свободен, группа выключена
    assert (g2.port, g2.enabled) == (0, False)
    c.remove_subscription(sub.id)                              # вторая группа — только из подписки
    assert [x.name for x in c.store.groups] == ["новое"]
    c.remove_group(g.id)
    assert not c.store.groups and c.store.selected_group() is None


def test_connect(tmp_path, monkeypatch):
    """Клик по серверу — в группе его подписки; нет её — новая группа подписки с портом, включена."""
    c = _ctrl(tmp_path, monkeypatch)
    c.add_subscription(Subscription("s", "https://a.example.ru/1"))
    sub = c.store.subscriptions[0]
    c.add_manual("trojan://pass@h.com:443#a\n")
    c.store.set_servers(sub.id, parse_text("trojan://p@x.com:443#x\ntrojan://p@x.com:444#y\n")[0])
    (a,), (x, y) = c.store.servers[MANUAL], c.store.servers[sub.id]
    monkeypatch.setattr(ThreadPool, "submit", lambda self, fn, *args: None)
    monkeypatch.setattr(loopback, "port_free", lambda port: True)

    other = c.add_group("g", [])                               # выбранная группа клик не получает
    c.connect(x)
    g = c.store.sub_group(sub.id)
    assert (g.name, [m.sub_id for m in g.members], g.port, g.enabled) == ("s", [sub.id], 10808, True)
    assert c.store.resolve(g) == x
    assert c.store.selected_group() == g and not other.members
    c.connect(y)
    assert len(c.store.groups) == 2 and c.store.resolve(g) == y
    c.connect(a)                                               # другая подписка — своя группа, следующий порт
    m = c.store.sub_group(MANUAL)
    assert (m.name, m.port, m.enabled) == (MANUAL_NAME, 10809, True)

    g.members = [Member(MANUAL)]                               # подписки нет в своей группе — сервер добавляется
    c.connect(x)
    assert c.store.resolve(g) == x and g.members[1] == Member(sub.id, x.id, x.name)
    c.remove_group(g.id)                                       # группа удалена — клик создаёт новую
    c.connect(x)
    g = c.store.sub_group(sub.id)
    assert g.port == 10808
    g.members.append(Member(MANUAL))
    c.remove_subscription(sub.id)                              # группа с другими участниками остаётся без связи
    assert g in c.store.groups and not g.sub_id


def test_state_version(tmp_path):
    """Файл другой версии: только настройки, прежний — в state.json.bak."""
    old = {"settings": {"first_port": 2000, "unknown": 1}, "subscriptions": [{"name": "s", "url": "https://x/1"}],
           "bindings": [{"port": 1080, "sub_id": "s1", "enabled": True}]}
    path = tmp_path / "state.json"
    path.write_text(json.dumps(old), "utf-8")
    s = Store(path)
    s.load()
    assert s.settings == Settings(first_port=2000, clash_api_secret=s.settings.clash_api_secret)
    assert not s.subscriptions and not s.groups and s.backup == tmp_path / "state.json.bak"
    assert json.loads(s.backup.read_text("utf-8")) == old

    s.groups = [Group("g", [Member(MANUAL)], port=1080, enabled=True)]
    s.rules = [Rule("r", action=GROUP, group_id=s.groups[0].id)]
    s.save()
    again = Store(path)
    again.load()
    assert again.backup is None and again.groups == s.groups and again.rules == s.rules


def test_view_persists_and_old_file_reads(tmp_path, monkeypatch):
    """Файл без вида окна и времени загрузки подписки читается без сброса: новые поля — по умолчанию."""
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"version": 1, "subscriptions": [{"name": "a", "url": "https://a/1", "id": "s1"}],
                                "groups": [{"name": "g", "id": "g1"}]}), "utf-8")
    s = Store(path)
    s.load()
    assert s.subscriptions[0].updated == 0 and s.view.grouping == "sub" and not s.backup
    c = Controller(s)
    c.set_view(grouping="country", sort="ping", alive=True)
    c.set_collapsed("country:DE", True)
    s2 = Store(path)
    s2.load()
    assert (s2.view.grouping, s2.view.sort, s2.view.alive) == ("country", "ping", True)


def test_group_members(tmp_path, monkeypatch):
    c = _ctrl(tmp_path, monkeypatch)
    c.add_subscription(Subscription("a", "https://a.example.ru/1"))
    sub = c.store.subscriptions[0].id
    c.store.set_servers(sub, parse_text("trojan://p@h.com:1#a1\ntrojan://p@h.com:2#a2\n")[0])
    c.add_manual("trojan://pass@h.com:443#m1\n")
    a1, a2 = c.store.servers[sub]
    m1 = c.store.servers[MANUAL][0]
    g = c.add_group("g", [Member(sub, a2.id, a2.name), Member(MANUAL)], a2)
    c.add_sub_to_group(g.id, sub)   # подписка целиком заменяет свой отдельный сервер
    assert [(m.sub_id, m.server_id) for m in g.members] == [(MANUAL, ""), (sub, "")]
    assert c.store.resolve(g) is a2
    c.remove_member(g.id, g.members[1])  # ушёл рабочий — рабочим становится первый из оставшихся
    assert [m.sub_id for m in g.members] == [MANUAL] and c.store.resolve(g) is m1
