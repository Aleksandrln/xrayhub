"""Controller без ядра: добавление подписок из вставленного текста, группы, набор портов для ядра."""
import json
import threading
from email.message import Message
from types import SimpleNamespace

from app import ports, tun
from app.conns import _Traffic, _Totals
from app.controller import Controller
from app.models import AUTO_GROUP, GROUP, Group, Ref, Rule, Settings, Subscription
from app.store import MANUAL, Store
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
    c.store.set_servers(MANUAL, parse_text("trojan://pass@h.com:443#a\ntrojan://pass@h.com:444#b\n")[0])
    a, b = c.store.servers[MANUAL]
    monkeypatch.setattr(exes, "check_xray", lambda path: (True, ""))
    applied = []
    c.ports.core, c.ports.status = SimpleNamespace(apply=applied.append), Status(State.RUNNING)
    ga = Group("a", [Store.ref(a), Store.ref(b)], working=a.id, port=1080, enabled=True)
    gb = Group("b", [Store.ref(a), Store.ref(b)], working=a.id, port=1081, enabled=True)
    c.store.groups = [ga, gb]
    c._sync()
    gb.working = b.id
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
    c.store.set_servers(MANUAL, parse_text("trojan://pass@h.com:443#a\n")[0])
    (srv,) = c.store.servers[MANUAL]
    g = Group("g", [Store.ref(srv)], working=srv.id, port=10808, enabled=True)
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
    c.set_group_enabled(g.id, False)                                                    # порт выключен
    assert applied[-1]["route"]["rules"][3]["outbound"] == DIRECT
    c.store.rules[0].group_id = "nope"                                                  # группы нет
    c._sync_routing()
    assert applied[-1]["route"]["rules"][3]["outbound"] == DIRECT
    c.store.rules[0].group_id = g.id
    c.remove_group(g.id)                                       # приложения группы — в «Все остальные»
    assert [r.name for r in c.store.rules] == ["torrent", "off"]
    assert [r.get("outbound", r["action"]) for r in applied[-1]["route"]["rules"][3:]] == ["reject"]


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


def _two_subs(tmp_path, monkeypatch):
    """Контроллер без ядра: подписка s (x, y, z) и ручные серверы (a); 10809 занят другой программой."""
    c = _ctrl(tmp_path, monkeypatch)
    c.add_subscription(Subscription("s", "https://a.example.ru/1"))
    sub = c.store.subscriptions[0]
    c.store.set_servers(MANUAL, parse_text("trojan://pass@h.com:443#a\n")[0])
    c.store.set_servers(sub.id, parse_text("trojan://p@x.com:443#x\ntrojan://p@x.com:444#y\n"
                                           "trojan://p@x.com:445#z\n")[0])
    monkeypatch.setattr(ThreadPool, "submit", lambda self, fn, *args: None)
    monkeypatch.setattr(loopback, "port_free", lambda port: port != 10809)
    return c, sub, c.store.servers[MANUAL][0], *c.store.servers[sub.id]


def test_connect_free_slot(tmp_path, monkeypatch):
    """Клик по серверу: свободный слот выбранной группы, закреплённый — только рабочий; «Вернуть» — шаг назад."""
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    assert c.connect(x) is None                                # групп нет — новая со свободным портом, включена
    (g,) = c.store.groups
    assert (g.name, g.pinned, g.free.server_id, g.working, g.port, g.enabled) == ("x", [], x.id, x.id, 10808, True)
    assert c.store.selected_group() is g

    change = c.connect(y)                                      # прежний свободный уходит
    assert (g.free.server_id, c.store.resolve(g)) == (y.id, y) and (change.old_name, change.new_name) == ("x", "y")
    assert c.connect(y) is None                                # он уже свободный — ничего не заменено
    c.pin(g.id)                                                # булавка: в закреплённые, слот пуст, рабочий тот же
    assert ([r.server_id for r in g.pinned], g.free, g.working) == ([y.id], None, y.id)
    assert c.connect(z) is None                                # слот был пуст — заменять нечего
    c.connect(y)                                               # закреплённый: только рабочий, свободный не меняется
    assert (g.free.server_id, g.working) == (z.id, y.id)
    c.connect(z)
    c1 = c.connect(x)
    c2 = c.connect(a)                                          # быстрые клики: в слоте последний
    assert g.free.server_id == a.id
    c.revert_free(c2)                                          # «Вернуть» откатывает на один шаг
    assert (g.free.server_id, g.working) == (x.id, x.id)
    c.revert_free(c1)
    assert (g.free.server_id, g.working) == (z.id, z.id)

    other = c.add_group("g")                                   # новая пустая группа выбрана, без порта
    assert (other.port, c.store.selected_group()) == (0, other)
    c.connect(x)                                               # порта нет — группа не включается
    assert (other.free.server_id, other.enabled) == (x.id, False)
    c.set_group_enabled(other.id, True)                        # включение назначает следующий за наибольшим порт
    assert (other.port, other.enabled) == (10810, True)        # 10809 занят другой программой


def test_pins(tmp_path, monkeypatch):
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    g = c.add_group("g")
    for s in (x, y):
        c.add_pinned(g.id, s)                                  # «Добавить сервер»: в конец закреплённых
    assert ([r.server_id for r in g.pinned], g.working) == ([x.id, y.id], x.id)
    c.connect(z)
    c.pick(g.id, x.id)                                         # клик по закреплённому в карточке
    assert (g.working, g.free.server_id) == (x.id, z.id)
    c.unpin(g.id, y.id)                                        # не рабочий — уходит из группы
    assert [r.server_id for r in g.pinned] == [x.id] and g.free.server_id == z.id
    c.unpin(g.id, x.id)                                        # рабочий — становится свободным, прежний уходит
    assert (g.pinned, g.free.server_id, g.working) == ([], x.id, x.id)
    c.add_pinned(g.id, x)                                      # свободный — закрепляется
    assert ([r.server_id for r in g.pinned], g.free) == ([x.id], None)
    c.add_pinned(g.id, y)
    c.connect(z)
    c.remove_from_group(g.id, z.id)                            # рабочий убран — первый закреплённый
    assert (g.free, g.working) == (None, x.id)
    c.remove_from_group(g.id, x.id)
    assert g.working == y.id
    c.remove_from_group(g.id, y.id)                            # серверов нет: рабочего нет, включение недоступно
    c.set_group_enabled(g.id, True)
    assert (g.refs, g.working, g.enabled) == ([], "", False)

    g2 = c.add_group("g")
    assert g2.name == "g (2)"
    c.add_pinned(g2.id, x)
    c.add_pinned(g.id, x)                                      # один сервер в двух группах
    c.connect(a)
    c.remove_subscription(sub.id)                              # серверы подписки уходят, группы остаются
    assert [r.server_id for r in g2.refs] == [a.id] and g2.working == a.id and not g.refs


def test_ports(tmp_path, monkeypatch):
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    g = c.new_group(x)
    g2 = c.new_group(y)
    assert (g.port, g2.port) == (10808, 10810)
    assert c.set_port(g.id, 10810) == "порт 10810 уже у группы «y»"
    assert c.set_port(g.id, 70000) == "порт должен быть от 1024 до 65535"
    assert c.set_port(g.id, 80) == "порт должен быть от 1024 до 65535"
    assert c.set_port(g.id, 0) == "порт должен быть от 1024 до 65535"
    assert g.port == 10808                                     # ошибка — ничего не меняется
    assert c.set_port(g.id, 2000) == ""
    assert (g.port, g.enabled) == (2000, True)
    g3 = c.add_group("p")
    c.add_pinned(g3.id, z)
    c.set_all(True)                                            # группы без порта не включаются
    assert (g.enabled, g2.enabled, g3.enabled) == (True, True, False)
    assert c.set_port(g2.id, 10811) == "" and g2.port == 10811
    c.remove_group(g2.id)
    assert c.free_port() == 10808                              # наибольший порт ушёл — снова с первого


def test_rename_and_remove_selected(tmp_path, monkeypatch):
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    g, g2 = c.new_group(x), c.new_group(y)
    assert c.rename_group(g.id, "  ") == "введите название"
    assert c.rename_group(g.id, " y ") == "группа «y» уже есть"
    assert c.rename_group(g.id, " y2 ") == "" and g.name == "y2"
    assert c.rename_group(g.id, "y2") == ""                    # своё же имя
    assert c.store.selected == g2.id
    c.select_group("")                                         # смена вкладки: выбора нет, клик ничего не меняет
    assert c.store.selected_group() is None and c.connect(z) is None
    assert len(c.store.groups) == 2 and g.free.server_id == x.id and g2.free.server_id == y.id
    c.select_group(g2.id)
    c.remove_group(g2.id)                                      # выбранной становится первая оставшаяся
    assert c.store.selected == g.id
    c.remove_group(g.id)
    assert c.store.selected == ""


def test_choose_fastest(tmp_path, monkeypatch):
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    g = c.new_group(x)
    for s in (y, z):
        c.add_pinned(g.id, s)
    c.pings.ms.update({x.id: None, y.id: 120, z.id: 80})
    c.choose_fastest(g.id)
    assert g.working == z.id
    c.pings.ms.update({y.id: 40, z.id: -1})                    # z ещё проверяется — не в счёт
    c.choose_fastest(g.id)
    assert g.working == y.id
    c.pings.ms.update({x.id: None, y.id: None, z.id: None})    # все недоступны — рабочий прежний
    c.choose_fastest(g.id)
    assert g.working == y.id
    events = []
    while not c.events.empty():
        events.append(c.events.get())
    assert ("info", f"Рабочий: {z.name} · 80 мс") in events and events[-1] == ("error", "Нет доступных серверов")


def test_auto_groups(tmp_path, monkeypatch):
    """Отдельный сервер в правиле — автогруппа: одна на сервер, удаляется с последним приложением."""
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    manual = c.new_group(x)
    for name in ("tg", "discord", "steam"):
        c.save_rule(Rule(name, [f"{name}.exe"]))
    tg, discord, steam = c.store.rules
    c.move_to_server([tg.id], y)
    c.move_to_server([discord.id], y)
    (auto,) = c.store.auto_groups()
    assert (auto.kind, auto.name, [r.server_id for r in auto.pinned], auto.free, auto.working) == \
        (AUTO_GROUP, "y", [y.id], None, y.id)
    assert (auto.port, auto.enabled) == (10810, True) and c.store.rules_of(auto) == [tg, discord]
    assert c.store.selected_group() is manual                  # автогруппа не выбирается
    c.select_group(auto.id)
    c.connect(z)                                               # клик по списку автогруппы не меняет
    assert c.store.selected_group() is manual and auto.free is None and manual.free.server_id == z.id

    c.move_to_server([steam.id], x)                            # сервер в обычной группе и в автогруппе — допустимо
    ax = c.store.auto_group(x)
    assert ax is not manual and ax.port == 10811
    c.move_to_server([tg.id], x)                               # смена сервера: другие приложения остаются
    assert c.store.rules_of(auto) == [discord] and c.store.rules_of(ax) == [tg, steam]
    c.route_direct(discord.id, BLOCK)                          # последнее приложение ушло — автогруппа удалена
    assert c.store.group(auto.id) is None and (discord.action, discord.group_id) == (BLOCK, "")
    c.route_to_group(steam.id, manual.id)                      # перевод в обычную группу
    c.remove_rule(tg.id)
    assert not c.store.auto_groups() and c.free_port() == 10810

    c.save_rule(tg)                                            # правило вернулось, в конец списка
    c.move_to_server([tg.id], y)
    auto = c.store.auto_group(y)
    port = auto.port
    assert c.set_port(auto.id, 10900) == ""                    # новый порт — обычная группа, сразу
    assert (auto.kind, auto.port, auto.name, c.store.rules_of(auto)) == ("manual", 10900, "y", [tg])
    c.demote(auto.id, port)                                    # «Отменить»
    assert (auto.kind, auto.port) == (AUTO_GROUP, port)
    c.make_group(auto.id)                                      # «Сделать группой»
    c.move_to_server([discord.id], y)                          # у сервера снова нет автогруппы — новая
    twin = c.store.auto_group(y)
    assert twin is not auto
    c.demote(auto.id, port)                                    # отмена сливает её приложения в прежнюю
    assert c.store.auto_group(y) is auto and c.store.group(twin.id) is None
    assert c.store.rules_of(auto) == [discord, tg]
    for r in c.store.rules_of(auto):                           # «Перевести в группу» по одному приложению
        c.route_to_group(r.id, manual.id)
    assert c.store.group(auto.id) is None and c.store.rules_of(manual) == [discord, steam, tg]

    c.remove_group(manual.id)                                  # приложения группы — в «Все остальные»
    assert [r.name for r in c.store.rules] == []


def test_auto_server_change(tmp_path, monkeypatch):
    """Смена сервера автогруппы всем приложениям, объединение с автогруппой сервера, «Вернуть»."""
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    for name in ("tg", "discord", "steam"):
        c.save_rule(Rule(name, [f"{name}.exe"]))
    tg, discord, steam = c.store.rules
    c.move_to_server([tg.id], x)
    c.move_to_server([discord.id], x)
    c.move_to_server([steam.id], y)
    ax, ay = c.store.auto_group(x), c.store.auto_group(y)
    c.set_group_enabled(ax.id, False)
    assert c.set_auto_server(ax.id, x) is None                 # тот же сервер — ничего

    change = c.set_auto_server(ax.id, z)                       # сервер меняется всем, порт и включение те же
    assert (c.store.resolve(ax), ax.name, ax.port, ax.enabled) == (z, "z", 10808, False)
    assert c.store.rules_of(ax) == [tg, discord] and c.store.auto_group(x) is None
    c.revert_auto(change)
    assert (c.store.resolve(ax), ax.name) == (x, "x")

    change = c.set_auto_server(ax.id, y)                       # у y есть автогруппа — объединение
    assert c.store.group(ax.id) is None and c.store.rules_of(ay) == [tg, discord, steam]
    assert ay.enabled and [g.port for g in c.store.groups] == [10810]  # порт 10808 освободился
    c.revert_auto(change)                                      # автогруппа и порт вернулись, приложения — в неё
    ax = c.store.group(ax.id)
    assert (c.store.resolve(ax), ax.port, ax.enabled) == (x, 10808, False)
    assert c.store.rules_of(ax) == [tg, discord] and c.store.rules_of(ay) == [steam]
    assert c.store.auto_groups() == [ax, ay]

    change = c.set_auto_server(ax.id, y)
    monkeypatch.setattr(loopback, "port_free", lambda port: port not in (10808, 10809))
    c.revert_auto(change)                                      # прежний порт занят другой программой — новый
    assert c.store.group(ax.id).port == 10811

    change = c.remove_app(steam.id)                            # последнее приложение — автогруппа удалена
    assert c.store.rule(steam.id) is None and c.store.group(ay.id) is None
    c.revert_auto(change)                                      # правило и автогруппа на прежних местах
    assert c.store.rules == [tg, discord, steam] and c.store.rules_of(c.store.group(ay.id)) == [steam]
    assert c.remove_app(steam.id) and c.remove_app(tg.id) and c.store.rules == [discord]


def test_move_apps(tmp_path, monkeypatch):
    """Перенос приложений между автогруппами и в группу, объединение, «Вернуть»: одно применение на действие."""
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    manual = c.new_group(a)
    for name in ("tg", "discord", "steam", "zoom"):
        c.save_rule(Rule(name, [f"{name}.exe"]))
    tg, discord, steam, zoom = c.store.rules
    c.move_to_server([tg.id, discord.id], x)
    c.move_to_server([steam.id], y)
    ax, ay = c.store.auto_group(x), c.store.auto_group(y)
    c.set_group_enabled(ay.id, False)
    syncs = []
    monkeypatch.setattr(c, "sync", lambda: syncs.append(1))

    assert c.move_apps([steam.id], ay.id) is None              # уже в цели — ничего
    change = c.move_apps([tg.id], ay.id)                       # цель выключена — перенос разрешён, она не меняется
    assert c.store.rules_of(ay) == [tg, steam] and (ay.port, ay.enabled, c.store.resolve(ay)) == (10811, False, y)
    assert c.store.rules_of(ax) == [discord] and len(syncs) == 1
    c.revert_auto(change)
    assert c.store.rules_of(ax) == [tg, discord] and c.store.rules_of(ay) == [steam]

    change = c.move_apps([discord.id, tg.id, steam.id], ay.id)  # несколько: источник опустел и удалён
    assert c.store.group(ax.id) is None and c.store.rules_of(ay) == [tg, discord, steam] and len(syncs) == 3
    assert c.revert_auto(change) == []                         # автогруппа вернулась с портом и сервером
    ax = c.store.group(ax.id)
    assert (ax.port, c.store.resolve(ax), c.store.rules_of(ax)) == (10810, x, [tg, discord])
    assert c.store.auto_groups() == [ax, ay]

    change = c.move_apps([r.id for r in c.store.rules_of(ax)], manual.id)  # «Объединить с» обычной группой
    assert c.store.group(ax.id) is None and c.store.rules_of(manual) == [tg, discord]
    assert (manual.port, manual.working) == (10808, a.id)
    c.new_group(z)                                             # прежний порт автогруппы занят
    c.store.groups[-1].port = 10810
    (moved,) = c.revert_auto(change)
    assert moved == (c.store.group(ax.id), 10810) and c.store.group(ax.id).port == 10812

    change = c.move_to_server([steam.id, zoom.id], z)          # «Другой сервер…» нескольким: новая автогруппа
    az = c.store.auto_group(z)
    assert c.store.rules_of(az) == [steam, zoom] and c.store.group(ay.id) is None and az.enabled
    c.revert_auto(change)                                      # новая удалена, прежняя вернулась, zoom — без группы
    assert c.store.auto_group(z) is None and c.store.rules_of(c.store.group(ay.id)) == [steam]
    assert (zoom.action, zoom.group_id) == (DIRECT, "")
    assert c.move_to_server(["nope"], z) is None and c.store.auto_group(z) is None


def test_add_app(tmp_path, monkeypatch):
    """«+ Приложение»: своё правило приложения перенаправляется, общее — новое правило перед ним."""
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    c.save_rule(Rule("tg", ["C:\\Apps\\Telegram.exe"], enabled=False))
    c.save_rule(Rule("chat", ["slack.exe", "zoom.exe"]))
    tg, chat = c.store.rules
    c.move_to_server([chat.id], y)
    g = c.store.auto_group(y)
    assert c.app_rule("telegram.exe") is tg and c.app_rule("zoom.exe") is chat and c.app_rule("x.exe") is None
    assert c.add_app(g.id, "telegram.exe") is tg and (tg.action, tg.group_id, tg.enabled) == (GROUP, g.id, True)
    zoom = c.add_app(g.id, "zoom.exe")
    assert c.store.rules == [tg, zoom, chat] and zoom.processes == ["zoom.exe"]
    new = c.add_app(g.id, "steam.exe")
    assert c.store.rules[-1] is new and c.store.rules_of(g) == [tg, zoom, chat, new]


def test_server_key_survives_update(tmp_path, monkeypatch):
    """Подписка переименовала сервер и сменила транспорт: ссылка группы находит его по ключу."""
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    g = c.new_group(y)
    c.add_pinned(g.id, x)
    c.store.set_servers(sub.id, parse_text("trojan://p@x.com:443?type=ws#x-new\ntrojan://p@x.com:444?type=ws#y-new\n")[0])
    x2, y2 = c.store.servers[sub.id]
    assert x2.id != x.id and x2.key == x.key
    assert c.store.resolve(g) is y2 and [s.name for s in c.store.servers_of(g)] == ["x-new", "y-new"]
    assert g.working == y2.id and g.free.name == "y-new"
    c.store.set_servers(sub.id, [x2])                          # сервер пропал: ссылка остаётся, рабочего нет
    assert c.store.resolve(g) is None and g.free.server_id == y2.id


def test_migration_v1(tmp_path):
    """Группы версии 1: отдельные серверы — закреплённые, рабочий из подписки целиком — свободный."""
    servers = parse_text("trojan://p@x.com:443#x\ntrojan://p@x.com:444#y\n")[0]
    x, y = servers
    (m,) = parse_text("trojan://pass@h.com:443#a\n")[0]
    old = {"version": 1, "subscriptions": [{"name": "s", "url": "https://x/1", "id": "s1"}],
           "servers": {"s1": [s.to_dict() | {"source": "s1"} for s in servers], MANUAL: [m.to_dict()]},
           "groups": [{"name": "g", "id": "g1", "port": 1080, "enabled": True, "sub_id": "s1",
                       "members": [{"sub_id": "s1"}, {"sub_id": MANUAL, "server_id": m.id, "server_name": "a"}],
                       "server_id": y.id, "server_name": "y"},
                      {"name": "h", "id": "g2", "members": [{"sub_id": MANUAL, "server_id": m.id}],
                       "server_id": m.id}],
           "rules": [{"name": "r", "action": GROUP, "group_id": "g1"}], "selected": "g1"}
    path = tmp_path / "state.json"
    path.write_text(json.dumps(old), "utf-8")
    s = Store(path)
    s.load()
    g, h = s.groups
    assert s.backup is None and (tmp_path / "state.json.bak").exists()
    assert ([r.server_id for r in g.pinned], g.free.server_id, g.working, g.port, g.enabled) == \
        ([m.id], y.id, y.id, 1080, True)
    assert g.free == Ref("s1", y.id, y.key, "y") and s.resolve(g).name == "y"
    assert (h.pinned[0].server_id, h.free, h.working) == (m.id, None, m.id)
    assert s.rules[0].group_id == "g1" and s.selected_group() is g
    s.save()
    again = Store(path)
    again.load()
    assert again.groups == s.groups and json.loads(path.read_text("utf-8"))["version"] == 2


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

    s.groups = [Group("g", [Ref(MANUAL, "id1", "k", "a")], Ref(MANUAL, "id2"), "id2", 1080, True)]
    s.rules = [Rule("r", action=GROUP, group_id=s.groups[0].id)]
    s.save()
    again = Store(path)
    again.load()
    assert again.backup is None and again.groups == s.groups and again.rules == s.rules


def test_view_persists_and_old_file_reads(tmp_path, monkeypatch):
    """Файл без вида окна и времени загрузки подписки читается без сброса: новые поля — по умолчанию."""
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"version": 2, "subscriptions": [{"name": "a", "url": "https://a/1", "id": "s1"}],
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
