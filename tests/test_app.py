"""Controller без ядра: добавление подписок из вставленного текста, группы, набор портов для ядра."""
import contextlib
import json
import platform
import sys
import threading

import pytest
from email.message import Message
from types import SimpleNamespace

from app.actions import probe as probe_actions
from app.actions.groups import free_port
from app.actions.subs import Subscriptions
from app import controller
from app.controller import Controller
from app.services import children, ports, tun
from app.services import conns
from app.services.conns import Connections, Proc, _Traffic, _Totals
from app.services.loader import _parse_answer
from app.state.models import GROUP, OTHERS, Group, Rule, Subscription, device_hwid
from app.state.catalog import MANUAL, Catalog
from app.state.rules import RuleList
from app.state.store import Store
from common import certpin, loopback
from common.events import Event
from common.parser.models import Server
from common.parser.parse import parse_text
from common.processes import Node
from common.texts import T
from common.threads import ThreadPool
from engine import exes
from engine.routing.plan import BLOCK, DIRECT
from engine.singbox import layout
from engine.status import State, Status
from engine.xray import config as xray_config
from gui.pages.groups.shared import proxy_url


@pytest.fixture(autouse=True)
def _no_save_delay(monkeypatch):
    monkeypatch.setattr(controller, "_SAVE_DELAY", 0)


def _saved(c: Controller) -> None:
    """Отложенная запись state.json — сейчас: ThreadPool.submit в тестах бывает подменён."""
    c._save_later()


def _ctrl(tmp_path, monkeypatch) -> Controller:
    monkeypatch.setattr(Subscriptions, "refresh", lambda self, sub_id: None)
    return Controller(Store(tmp_path))


class _Core:
    """Ядро без xray: apply запоминает фрагменты и пользователей хаба, они сразу «подняты» (live)."""

    def __init__(self, ports_: ports.Ports, on_apply=None):
        self.applied, self.live, self.hub_port, self._on_apply = [], {}, 20001, on_apply
        ports_.core, ports_.status = self, Status(State.RUNNING)

    @property
    def active(self):
        return set(self.live)

    def apply(self, frags, users, port_rules=()):
        self.applied.append((dict(frags), dict(users)))
        self.port_rules = list(port_rules)
        self.live = dict(frags)
        if self._on_apply:
            self._on_apply(frags)

    def start(self):
        pass

    def stop(self):
        self.live = {}


class _Fronts:
    """Передние процессы без xray: порт открыт сразу."""

    def __init__(self, ports_: ports.Ports):
        self.specs, self.restarted, self.temporary_specs = {}, [], []
        ports_._fronts = self

    def apply(self, want):
        self.specs = dict(want)

    def restart(self, ports_):
        self.restarted.append(set(ports_))

    def up(self, port):
        return port in self.specs

    @contextlib.contextmanager
    def temporary(self, spec):
        self.temporary_specs.append(spec)
        yield 50000

    def close(self):
        pass


def test_collapsed_persists(tmp_path, monkeypatch):
    c = _ctrl(tmp_path, monkeypatch)
    c.subs.add(Subscription("a", "https://a.example.ru/1"))
    c.subs.add(Subscription("b", "https://a.example.ru/2"))
    a, b = (s.id for s in c.store.catalog.subscriptions)
    c.set_collapsed(a, True)
    c.set_collapsed(b, True)
    c.set_collapsed(b, False)
    _saved(c)
    s = Store(tmp_path)
    s.load()
    assert s.collapsed == {a}
    c.subs.remove(a)
    assert c.store.collapsed == set()


def test_group_swap(tmp_path, monkeypatch):
    c = _ctrl(tmp_path, monkeypatch)
    b, a = c.groups.add("b"), c.groups.add("a")                # новая — первой
    assert c.store.groups == [a, b]
    x = Group("x", auto_port=True)
    c.store.groups.insert(1, x)
    assert c.store.groups.near(b) == (x, None) and c.store.groups.near(x) == (a, b)
    c.groups.swap(b.id, x.id)
    _saved(c)
    s = Store(tmp_path)
    s.load()
    assert [(g.name, g.auto_port) for g in s.groups] == [("a", False), ("b", False), ("x", True)]


def test_sync_reuses_unchanged_fragments(tmp_path, monkeypatch):
    c = _ctrl(tmp_path, monkeypatch)
    c.store.catalog.set_servers(MANUAL, parse_text("trojan://pass@h.com:443#a\ntrojan://pass@h.com:444#b\n")[0])
    a, b = c.store.catalog.servers_in(MANUAL)
    core, fronts = _Core(c.ports), _Fronts(c.ports)
    ga = Group("a", [Catalog.ref(a), Catalog.ref(b)], working=a.id, port=1080, enabled=True)
    gb = Group("b", [Catalog.ref(a), Catalog.ref(b)], working=a.id, port=1081, enabled=True)
    c.store.groups[:] = [ga, gb]
    c._sync()
    assert core.applied[0][1] == {f"port-{g.id}": g.id for g in (ga, gb)} and set(fronts.specs) == {1080, 1081}
    gb.working = b.id
    c._sync()
    (first, _), (second, _) = core.applied
    assert second[ga.id] is first[ga.id]
    assert second[gb.id] is not first[gb.id] and second[gb.id].outbounds != first[gb.id].outbounds
    assert {1081} in fronts.restarted                                    # сменился сервер — соединения порта
    fronts.restarted.clear()
    ga.enabled = False
    c._sync()
    assert list(core.applied[-1][0]) == [gb.id] and core.applied[-1][0][gb.id] is second[gb.id]
    assert set(fronts.specs) == {1081} and not any(fronts.restarted)


def test_subscription_headers():
    assert Subscription("s", "https://x", "UA/1").headers == {"User-Agent": "UA/1", "Accept": "*/*"}
    h = Subscription("s", "https://x", "UA/1", hwid="abc").headers
    assert h["x-hwid"] == "abc" and {"x-device-os", "x-ver-os", "x-device-model"} <= h.keys()


def test_subscription_headers_ascii(monkeypatch):
    monkeypatch.setattr(platform, "node", lambda: "ДОМАШНИЙ-ПК")
    monkeypatch.setattr(platform, "release", lambda: "11")
    h = Subscription("s", "https://x", hwid="abc").headers
    assert h["x-device-model"] == "PC" and h["x-ver-os"] == "11"
    for v in h.values():
        v.encode("latin-1")
    monkeypatch.setattr(platform, "node", lambda: "Иван-Desktop")
    assert Subscription("s", "https://x", hwid="abc").headers["x-device-model"] == "Desktop"


def test_device_hwid():
    hwid = device_hwid()
    assert len(hwid) == 16 and int(hwid, 16) >= 0 and device_hwid() == hwid


def test_parse_subscription_refusal():
    stub = "vless://00000000-0000-0000-0000-000000000000@0.0.0.0:1?type=tcp#Stub\n"
    h = Message()
    assert _parse_answer(stub, h).refusal == ""
    h["X-Hwid-Not-Supported"] = "true"                      # регистр заголовков не важен
    a = _parse_answer(stub, h)
    assert a.refusal == "x-hwid-not-supported" and len(a.servers) == 1 and not a.errors
    h["x-hwid-max-devices-reached"] = "true"
    assert _parse_answer(stub, h).refusal == "x-hwid-max-devices-reached"


def test_group_port(tmp_path, monkeypatch):
    """Порт для запросов программы: выбранной работающей группы, иначе первой работающей; нет таких — None."""
    c = _ctrl(tmp_path, monkeypatch)
    ga, gb, gc = Group("a", port=1080, enabled=True), Group("b", port=1081, enabled=True), Group("c", port=1082)
    c.store.groups.extend([ga, gb, gc])
    c.ports._loaded = {g.id: ports._Loaded(("", ""), None) for g in (ga, gb, gc)}

    def port():
        if not (opening := c._group_port()):
            return 0
        with opening as p:
            return p
    monkeypatch.setattr(c.ports._fronts, "up", lambda port: True)
    assert port() == 1080
    c.store.selected = gb.id
    assert port() == 1081
    c.store.selected, ga.enabled, gb.enabled = gc.id, False, False   # выключенная не в счёт
    assert port() == 0


def test_check_cores(tmp_path, monkeypatch):
    """Версии ядер для тоста «Сохранено»: номера, предупреждение о непроверенной версии и о sing-box, который не
    запускается; ошибка xray — без версий."""
    c = _ctrl(tmp_path, monkeypatch)
    s = c.store.settings
    s.xray_path, s.singbox_path = "/c/xray", "/c/sing-box"
    xray, singbox = exes._tested("xray"), exes._tested("sing-box")
    monkeypatch.setattr(exes, "check_xray", lambda path: (True, f"Xray {xray} (Xray, Penetrates Everything.)"))
    monkeypatch.setattr(exes, "check_singbox", lambda path: (True, "sing-box version 1.13.0"))
    ok, versions, notes = c.check_cores()
    assert ok and versions == f"xray {xray} · sing-box 1.13.0" and "1.13.0" in notes and singbox in notes
    monkeypatch.setattr(exes, "check_singbox", lambda path: (False, "нет"))
    assert c.check_cores() == (True, f"xray {xray}", "нет")
    s.singbox_path = ""
    assert c.check_cores() == (True, f"xray {xray}", "")
    monkeypatch.setattr(exes, "check_xray", lambda path: (False, "Не найден"))
    assert c.check_cores() == (False, "Не найден", "")


def _drain(c):
    """События из очереди контроллера."""
    events = []
    while not c.events.empty():
        events.append(c.events.get())
    return events


def _routing_ctrl(tmp_path, monkeypatch, hub_stub=True):
    """hub_stub — ядру ничего не уходит: Ports.apply и push пропускаются (порт «передан ядру» — тест кладёт его
    в Ports._loaded)."""
    c = _ctrl(tmp_path, monkeypatch)
    c.store.catalog.set_servers(MANUAL, parse_text("trojan://pass@h.com:443#a\n")[0])
    (srv,) = c.store.catalog.servers_in(MANUAL)
    g = Group("g", [Catalog.ref(srv)], working=srv.id, port=10808, enabled=True)
    c.store.groups[:] = [g]
    c.store.settings.routing_enabled = True
    c.store.settings.xray_path, c.store.settings.singbox_path = "/opt/core/xray", "/opt/core/sing-box"
    monkeypatch.setattr(tun.processes, "running", lambda: [])
    monkeypatch.setattr(children.Children, "_poll", lambda self: None)   # опрос дерева — тест вызывает _step
    monkeypatch.setattr(children.processes, "tree", lambda: {})
    monkeypatch.setattr(exes, "check_singbox", lambda path: (True, "sing-box 1.14.2"))
    monkeypatch.setattr(ThreadPool, "submit", lambda self, fn, *args: fn(*args))
    if hub_stub:
        monkeypatch.setattr(ports.Ports, "apply", lambda self, want, listen, auth: None)
        monkeypatch.setattr(ports.Ports, "push", lambda self: set())
    applied = []
    c.tun._router = SimpleNamespace(apply=applied.append, stop=lambda: None, close=lambda: None, api=None,
                                    declined=False)
    return c, g, applied


def _verdicts(c: Controller) -> list[str]:
    """Цели правил пользователя в плане по порядку слотов: id группы, DIRECT или BLOCK."""
    entries = c.routing._planner.current.entries
    return [entries[s].target for s in sorted(s for s in entries if s != layout.OTHERS)]


def test_rule_target_follows_port_state(tmp_path, monkeypatch):
    c, g, applied = _routing_ctrl(tmp_path, monkeypatch)
    c.rules.set_on_port_down(DIRECT)
    c.rules.save(Rule("claude", ["claude.exe"], action=GROUP, group_id=g.id))
    c.rules.save(Rule("torrent", ["qbittorrent.exe"], action=BLOCK))
    c.rules.save(Rule("off", ["x.exe"], enabled=False))
    rules = applied[-1]["route"]["rules"]
    assert _verdicts(c) == [DIRECT, BLOCK]                                             # порт не поднят
    assert {"(?i)(^|[\\\\/])xray$", "(?i)(^|[\\\\/])sing\\-box$"} <= set(rules[2]["process_path_regex"])

    c.ports._loaded[g.id] = ports._Loaded(("", ""), None)                          # сервер передан ядру
    c.routing.sync()
    assert _verdicts(c) == [g.id, BLOCK]
    assert c.routing.targets[c.store.rules[0].id] == g.id
    assert list(c.routing._planner.current.app_rules.values()) == [g.id]
    c.ports._front_errors[10808] = "порт занят другой программой"                    # приложения — мимо порта
    c.routing.sync()
    assert _verdicts(c)[0] == g.id
    c.ports.errors[g.id] = "xray не принял конфиг сервера"
    c.routing.sync()
    assert _verdicts(c)[0] == DIRECT

    del c.ports.errors[g.id]
    c.groups.power(g, False)                            # группа выключена — правило пропускается, как выключенное
    c.routing.sync()
    assert _verdicts(c) == [BLOCK]
    c.groups.power(g, True)
    c.store.rules[0].group_id = "nope"                                                  # группы нет
    c.routing.sync()
    assert _verdicts(c)[0] == DIRECT
    c.store.rules[0].group_id = g.id
    c.groups.remove(g.id)                                       # приложения группы — в «Все остальные»
    assert [r.name for r in c.store.rules] == ["torrent", "off"]
    assert _verdicts(c) == [BLOCK]
    c.rules.save(Rule("ports only", domains=["x.com"], via_tun=False, via_ports=True))       # не для TUN
    assert _verdicts(c) == [BLOCK]


def test_children_follow_parent_rule(tmp_path, monkeypatch):
    """Потомок без своего правила — в условиях правила предка (имя exe), пока включены настройка и флажок у правила."""
    c, _, _ = _routing_ctrl(tmp_path, monkeypatch)
    c.store.settings.children = True
    monkeypatch.setattr(children.processes, "tree", lambda: {10: children.Node(1, "steam", "/usr/bin/steam", 10),
                                                             11: children.Node(10, "game", "/opt/games/game", 11)})
    c.rules.save(Rule("steam", ["steam"], action=DIRECT, children=True))
    c.children._step()

    def regex() -> list[str]:
        (e,) = [e for e in c.routing._planner.current.entries.values() if e.rule_id != OTHERS]
        return e.rules[0]["process_path_regex"]

    c.routing.sync()
    assert regex() == ["(?i)(^|[\\\\/])steam$", "(?i)(^|[\\\\/])game$"]
    c.store.rules[0].children = False
    c.routing.sync()
    assert regex() == ["(?i)(^|[\\\\/])steam$"]
    c.store.rules[0].children = True
    c.store.settings.children = False
    c.routing.sync()
    assert regex() == ["(?i)(^|[\\\\/])steam$"]


def test_block_unknown_needs_children(tmp_path, monkeypatch):
    """Отказ неизвестным — только пока действует правило с «Включая дочерние процессы»."""
    c, _, _ = _routing_ctrl(tmp_path, monkeypatch)
    assert c.store.settings.block_unknown                                       # включено по умолчанию
    monkeypatch.setattr(children.processes, "tree", lambda: {})
    c.rules.save(Rule("steam", ["steam"], action=DIRECT, children=True))
    assert not c.children._hold                                                 # настройка children выключена
    c.store.settings.children = True
    c.routing.sync()
    assert c.children._hold
    c.store.rules[0].children = False
    c.routing.sync()
    assert not c.children._hold


def test_children_skip_rule_of_disabled_group(tmp_path, monkeypatch):
    """Своё правило, даже недействующее (выключено или его группа), отменяет наследование: процесс и его потомки
    идут по «Все остальные»."""
    c, g, _ = _routing_ctrl(tmp_path, monkeypatch)
    c.store.settings.children = True
    monkeypatch.setattr(children.processes, "tree", lambda: {10: children.Node(1, "steam", "/usr/bin/steam", 10),
                                                             11: children.Node(10, "game", "/opt/games/game", 11)})
    c.rules.save(Rule("steam", ["steam"], action=DIRECT, children=True))
    c.rules.save(Rule("game", ["game"], action=GROUP, group_id=g.id))
    c.groups.power(g, False)
    c.children._step()

    def regex() -> list[str]:
        (e,) = [e for e in c.routing._planner.current.entries.values() if e.rule_id != OTHERS]
        return e.rules[0]["process_path_regex"]

    c.routing.sync()
    assert regex() == ["(?i)(^|[\\\\/])steam$"]
    c.groups.power(g, True)
    c.store.rules[1].enabled = False
    c.routing.sync()
    assert regex() == ["(?i)(^|[\\\\/])steam$"]
    c.store.rules.delete({c.store.rules[1].id})
    c.routing.sync()
    assert regex() == ["(?i)(^|[\\\\/])steam$", "(?i)(^|[\\\\/])game$"]


def test_others_through_group(tmp_path, monkeypatch):
    c, g, applied = _routing_ctrl(tmp_path, monkeypatch)
    others = c.store.rules.others
    c.rules.route_to_group(OTHERS, g.id)
    assert c.routing.targets[OTHERS] == BLOCK
    c.rules.set_on_port_down(DIRECT)                                                 # порт не поднят
    assert c.routing.targets[OTHERS] == DIRECT
    c.ports._loaded[g.id] = ports._Loaded(("", ""), None)
    c.routing.sync()
    assert c.routing.targets[OTHERS] == g.id and c.routing._planner.current.app_rules == {"slot-others": g.id}
    others.enabled = False                                    # из прежней версии: при загрузке включается
    c.store.save()
    s = Store(tmp_path)
    s.load()
    assert (s.rules.others.action, s.rules.others.group_id, s.settings.on_port_down) == (GROUP, g.id, DIRECT)
    assert s.rules.others.enabled

    (srv,) = c.store.catalog.servers_in(MANUAL)
    assert c.apps.move_to_server([OTHERS], srv) is None       # «Через» → сервер: группа только из него — g, уже там
    c.groups.remove(g.id)                                     # группы нет — «Если порт остановлен»
    assert (others.action, others.group_id) == (DIRECT, "")
    c.apps.move_to_server([OTHERS], srv)                      # новая группа сервера держится на «Все остальные»
    auto = c.store.server_group(srv)
    assert auto.auto_port and c.store.rules.of(auto) == [others]

    change = c.apps.move_others(BLOCK)                        # из группы — в «Блокировать», группа опустела
    assert (others.action, others.group_id) == (BLOCK, "") and not c.store.groups.get(auto.id)
    assert c.routing.targets[OTHERS] == BLOCK and c.apps.move_others(DIRECT) is None
    c.apps.revert(change)
    assert (others.action, others.group_id) == (GROUP, auto.id) and c.store.groups.get(auto.id)


def test_core_failed_port_down(tmp_path, monkeypatch):
    """Ядро в сбое — порты не работают: правила по on_port_down, пока ядро снова не запустится."""
    c, g, _ = _routing_ctrl(tmp_path, monkeypatch)
    c.rules.set_on_port_down(DIRECT)
    c.rules.save(Rule("claude", ["claude.exe"], action=GROUP, group_id=g.id))
    c.ports._loaded[g.id] = ports._Loaded(("", ""), None)
    c.routing.sync()
    assert _verdicts(c) == [g.id]
    c.ports._on_core("state", {"state": State.FAILED, "detail": "не найден xray.exe"})
    assert _verdicts(c) == [DIRECT]
    c.ports._on_core("state", {"state": State.RUNNING, "detail": ""})
    assert _verdicts(c) == [g.id]


def test_hub_port_moved(tmp_path, monkeypatch):
    """Ядро сменило порт хаба (прежний занят) — новая раскладка sing-box с новым портом."""
    c, g, applied = _routing_ctrl(tmp_path, monkeypatch)
    c.ports._loaded[g.id] = ports._Loaded(("", ""), None)
    c.rules.save(Rule("claude", ["claude.exe"], action=GROUP, group_id=g.id))
    lay = c.routing._planner.current.layout
    assert lay.upstream_port == c.ports.hub_port
    c.ports.core.hub_port += 1
    c.ports._on_core("hub", {"port": c.ports.core.hub_port})
    new = c.routing._planner.current.layout
    assert new.upstream_port == c.ports.hub_port and new.gen != lay.gen and _verdicts(c) == [g.id]


def test_new_layout_after_singbox_stop(tmp_path, monkeypatch):
    """Выбор selector sing-box хранит в cache.db: после его остановки или сбоя план — с новой раскладкой (gen)."""
    c, _, _ = _routing_ctrl(tmp_path, monkeypatch)
    c.rules.save(Rule("claude", ["claude.exe"], action=DIRECT))
    gen = c.routing._planner.current.layout.gen
    c.routing.sync()
    assert c.routing._planner.current.layout.gen == gen
    c.tun._on_router("state", {"state": State.FAILED, "detail": "x"})
    c.routing.sync()
    assert c.routing._planner.current.layout.gen != gen


def _want(servers: dict[int, Server]) -> list[tuple[Group, Server]]:
    """Ports.apply: порт → сервер; id группы — её порт."""
    return [(Group(str(port), port=port, enabled=True, id=port), srv) for port, srv in servers.items()]


def test_push_restarts_switched_fronts(tmp_path, monkeypatch):
    """Ядро сменило сервер порта — передний процесс порта перезапускается; порт пропал — передний останавливается,
    ошибка переднего снимается; порты без серверов — ядро останавливается."""
    c = _ctrl(tmp_path, monkeypatch)
    p = c.ports
    core, fronts = _Core(p), _Fronts(p)
    trojan = parse_text("trojan://pass@h.com:443#a\ntrojan://pass@h.com:444#b\n")[0]
    p.apply(_want({1: trojan[0], 2: trojan[0]}), "0.0.0.0")
    assert p.push() == set() and fronts.restarted == [set()]
    spec = fronts.specs[1]
    assert (spec.listen, spec.hub_port) == ("0.0.0.0", 20001) and spec.user_id == loopback.user_id(p.secret, "port-1")
    p.apply(_want({1: trojan[1], 2: trojan[0]}), "0.0.0.0")
    assert p.push() == {1} and fronts.restarted[-1] == {1}
    p._front_errors[2] = "порт занят другой программой"
    p.apply(_want({1: trojan[1]}), "0.0.0.0")
    p.push()
    assert set(fronts.specs) == {1} and not p._front_errors and core.applied[-1][1] == {"port-1": 1}
    p.set_app_users({"slot-1": 1})
    p.push()
    assert core.applied[-1][1] == {"port-1": 1, "slot-1": 1}
    p.apply(_want({}), "0.0.0.0")
    p.push()
    assert core.live == {} and fronts.specs == {}


def test_port_password(tmp_path, monkeypatch):
    """Пароль портов: передним процессам, запросам программы и в скопированный адрес; основной xray не меняется."""
    monkeypatch.setattr(loopback, "port_headers", {})
    c = _ctrl(tmp_path, monkeypatch)
    core, fronts = _Core(c.ports), _Fronts(c.ports)
    srv = parse_text("trojan://pass@h.com:443#a")[0][0]
    c.ports.apply(_want({1: srv}), loopback.HOST)
    c.ports.push()
    assert fronts.specs[1].auth is None and loopback.port_headers == {}
    live = core.live[1]
    c.ports.apply(_want({1: srv}), loopback.HOST, ("me", "a@b"))
    assert c.ports.push() == set() and core.live[1] is live
    assert fronts.specs[1].auth == ("me", "a@b") and "Proxy-Authorization" in loopback.port_headers
    g = Group("g", port=1)
    assert proxy_url(c, g, "http") == "http://127.0.0.1:1"
    c.store.settings.port_password = "a@b"
    assert proxy_url(c, g, "http") == "http://xrayhub:a%40b@127.0.0.1:1"


def test_exit_ip(tmp_path, monkeypatch):
    c = _ctrl(tmp_path, monkeypatch)
    monkeypatch.setattr(c.pings, "submit", lambda fn, *args: fn(*args))
    answers = ["fl=1\nip=1.2.3.4\nloc=DE\n", "<html>"]
    c.store.settings.ip_url = "https://ip.test/"
    urls = []
    monkeypatch.setattr(probe_actions, "fetch",
                        lambda url, parse, timeout, port: urls.append(url) or parse(answers.pop(0), None))
    _drain(c)
    for _ in range(2):
        c.probe.exit_ip(Group("g", port=1))
    (found, text), (failed, _) = _drain(c)
    assert found == Event.INFO and "1.2.3.4" in text and "DE" in text and failed == Event.ERROR
    assert urls == ["https://ip.test/"] * 2


@pytest.mark.parametrize("body, result", [
    ("fl=1\nip=2a01::1\nloc=DE\n", ("2a01::1", "DE")),
    ('{"ip": "1.2.3.4", "country": "DE", "loc": "50.1,8.6"}', ("1.2.3.4", "DE")),
    ('{"query": "1.2.3.4", "country": "Germany", "countryCode": "DE"}', ("1.2.3.4", "DE")),
    ("1.2.3.4\n", ("1.2.3.4", "")),
    ('"1.2.3.4"', None), ("[]", None), ("{}", None), ("7", None), ("<a href=x>", None), ("", None)])
def test_parse_ip(body, result):
    if result:
        assert probe_actions._parse_ip(body, None) == result
    else:
        with pytest.raises(ValueError, match=T.groups.ip_bad_answer):
            probe_actions._parse_ip(body, None)


def test_routing_off(tmp_path, monkeypatch):
    c, _, applied = _routing_ctrl(tmp_path, monkeypatch)
    c.set_routing(False)
    assert applied[-1] is None
    monkeypatch.setattr(exes, "check_singbox", lambda path: (False, "Не найден sing-box.exe"))
    c.set_routing(True)
    assert applied[-1] is None and c.tun.status == Status(State.FAILED, "Не найден sing-box.exe")


def test_conflicts(tmp_path, monkeypatch):
    """Другие перехватчики — при запуске sing-box: короткое предупреждение и Tun.conflicts для рамки «Правил»."""
    c, _, _ = _routing_ctrl(tmp_path, monkeypatch)
    monkeypatch.setattr(tun.processes, "running", lambda: [("Proxifier.exe", ""), ("happ.exe", ""), ("a.exe", "")])
    c.routing.sync()
    assert c.tun.conflicts == ["Happ", "Proxifier"]
    events = _drain(c)
    assert any(kind == "error" and "Happ, Proxifier" in args[0] for kind, *args in events)
    c.set_routing(False)
    assert c.tun.conflicts == []


def test_rules_order_duplicate_check(tmp_path, monkeypatch):
    """Адреса и сети — в порядке проверки и перед приложениями; «Выше» и «Ниже» — только среди своего вида."""
    c, g, _ = _routing_ctrl(tmp_path, monkeypatch)
    c.rules.save(Rule("app", ["x.exe"]))
    for name in "abcd":
        c.rules.save(Rule(name, domains=[f"{name}.com"]))
    assert [r.name for r in c.store.rules] == ["a", "b", "c", "d", "app"]
    a, b, _, d, app = c.store.rules
    c.rules.move_past(a.id, d.id)
    assert [r.name for r in c.store.rules] == ["b", "c", "d", "a", "app"]
    c.rules.move_past(a.id, b.id)
    c.rules.move_past(a.id, app.id)  # разного вида — на месте
    c.rules.move_past(a.id, a.id)
    assert [r.name for r in c.store.rules] == ["a", "b", "c", "d", "app"]
    c.rules.save(Rule("app2", ["y.exe"]))
    c.rules.move_past(c.store.rules[-1].id, app.id)  # среди приложений — тоже
    assert [r.name for r in c.store.rules] == ["a", "b", "c", "d", "app2", "app"]
    c.store.rules.remove(c.store.rules[-2])
    c.store.rules.remove(d)
    dup = c.rules.duplicate(c.store.rules[1].id)
    assert [r.name for r in c.store.rules] == ["a", "b", "b", "c", "app"] and dup.id != c.store.rules[1].id
    dup.domains.append("z.com")
    assert c.store.rules[1].domains == ["b.com"]

    assert c.rules.check(Rule(ports=[443, "8000-9000"], ip_cidr=["10.0.0.0/8"])) == ""
    assert "порт" in c.rules.check(Rule(ports=["99999"]))
    assert "IP" in c.rules.check(Rule(ip_cidr=["example.com"]))
    assert c.rules.check(Rule(action=GROUP, group_id="nope")) == "выберите группу"
    assert c.rules.check(Rule("", ["x.exe"], action=GROUP, group_id=g.id)) == ""
    assert "«Все остальные»" in c.rules.check(Rule(action=GROUP, group_id=g.id))  # без условий — весь трафик
    assert "не сочетаются" in c.rules.check(Rule("", ["x.exe"], domains=["x.com"]))
    assert c.rules.check(c.store.rules.others) == ""

    s = Store(tmp_path)
    s.load()
    assert [r.name for r in s.rules] == ["a", "b", "b", "c", "app"]


def test_rules_add():
    """В конец своего вида; exe, у которого уже есть правило, остаётся в нём, опустевшее правило не добавляется."""
    rules = RuleList([Rule("web", domains=["a.com"]), Rule("x", ["a.exe"])])
    rules.add([Rule("", ["C:\\A\\A.exe", "b.exe"]), Rule("", ["b.exe"]), Rule("lan", ip_cidr=["10.0.0.0/8"])])
    assert [(r.name, r.processes) for r in rules] == [("web", []), ("lan", []), ("x", ["a.exe"]), ("", ["b.exe"])]


def test_rules_switch_group(tmp_path, monkeypatch):
    """Правило и группа включаются независимо: выключение всех правил группу не выключает (порт может быть нужен
    не только правилам), кнопка группы правил не меняет, включение правила группу не включает; правила выключенной
    группы пропускаются, как выключенные."""
    c, g, _ = _routing_ctrl(tmp_path, monkeypatch)
    a, b = Rule("", ["a.exe"], action=GROUP, group_id=g.id), Rule("", ["b.exe"], action=GROUP, group_id=g.id)
    c.rules.save(a)
    c.rules.save(b)
    c.rules.set_enabled(a.id, False)
    c.rules.set_enabled(b.id, False)
    assert g.enabled and g.port == 10808
    c.rules.set_enabled(a.id, True)
    assert c.routing.targets.keys() >= {a.id} and b.id not in c.routing.targets
    c.groups.set_enabled(g.id, False)                           # правила выключенной группы пропускаются
    assert (g.enabled, a.enabled, b.enabled) == (False, True, False) and a.id not in c.routing.targets
    c.groups.set_enabled(g.id, True)
    assert (g.enabled, a.enabled, b.enabled) == (True, True, False) and a.id in c.routing.targets
    c.groups.set_enabled(g.id, False)
    c.rules.set_enabled(b.id, True)                             # группа остаётся выключенной
    assert (g.enabled, a.enabled, b.enabled) == (False, True, True) and b.id not in c.routing.targets


def test_rules_merge_split(tmp_path, monkeypatch):
    """Объединяются только правила приложений с той же целью и включённостью; разгруппировка — на месте исходного."""
    c, _, _ = _routing_ctrl(tmp_path, monkeypatch)
    rules = c.store.rules
    for r in (Rule("", [], ports=[443]), Rule("", ["a.exe"]), Rule("", ["c.exe", "e.exe"]),
              Rule("", ["d.exe"], enabled=False), Rule("", ["b.exe"], action=BLOCK)):
        c.rules.save(r)
    site, a, cc, *_ = rules
    assert rules.mergeable(cc.id, True) == [a] and not rules.mergeable(site.id, True)
    assert not rules.mergeable(rules.others.id, True)
    a.children = True
    assert rules.mergeable(cc.id, True) == [] and rules.mergeable(cc.id, False) == [a]  # флажок скрыт — не мешает
    a.children = False
    c.rules.merge(cc.id, {a.id, site.id})
    assert rules[1] is cc and cc.processes == ["c.exe", "e.exe", "a.exe"] and a not in rules and site in rules
    c.rules.split(cc.id)
    assert [r.processes for r in rules[1:4]] == [["c.exe"], ["e.exe"], ["a.exe"]]
    assert rules[1].id == cc.id and rules[2].action == cc.action and not rules[2].name
    assert not rules.split(rules[1].id)
    s = Store(tmp_path)
    s.load()
    assert [r.processes for r in s.rules][1:4] == [["c.exe"], ["e.exe"], ["a.exe"]]


def test_traffic_speed():
    assert _Totals(12.0, 3000, 500).speed(_Totals(10.0, 1000, 700)) == _Traffic(1000.0, 0.0)   # счётчик сброшен


def test_conn_procs(monkeypatch):
    """Процесс — по локальному адресу соединения, затем по сокету на всех адресах; ищется один раз. Родитель
    и предки — по дереву процессов, только с parents."""
    calls, trees = [], []
    monkeypatch.setattr(conns.processes, "socket_owners",
                        lambda: calls.append(1) or {("tcp", "172.19.0.1", 5): 7, ("udp", "", 6): 8})
    monkeypatch.setattr(conns.processes, "tree", lambda: trees.append(1) or {
        7: Node(3, "git.exe", "", 5), 3: Node(1, "cmd.exe", "", 2), 1: Node(0, "explorer.exe", "", 1)})
    monkeypatch.setattr(conns.processes, "command_line", lambda pid: f"cmd{pid}")
    c = Connections(lambda *a: None)
    items = [{"id": "a", "metadata": {"network": "tcp", "sourceIP": "172.19.0.1", "sourcePort": "5"}},
             {"id": "b", "metadata": {"network": "udp", "sourceIP": "172.19.0.1", "sourcePort": "6"}},
             {"id": "c", "metadata": {"network": "tcp", "sourceIP": "172.19.0.1", "sourcePort": "9"}}]
    assert c._find_procs(items, False) == {} and not calls                  # не на странице «Соединения»
    assert c._find_procs(items, True)["a"] == Proc(7, "cmd7") and not trees    # наследования нет — без предков
    c.procs = c._find_procs(items, True, True)
    git = Proc(7, "cmd7", "cmd.exe", ((3, 2), (1, 1)))
    assert c.procs == {"a": git, "b": Proc(8, "cmd8"), "c": Proc()}
    assert c._find_procs(items[:2], True) == {"a": git, "b": Proc(8, "cmd8")} and len(calls) == 2 and trees == [1]
    c.close()


def test_conn_poll_not_queued_twice(monkeypatch):
    """Пока опрос в очереди или идёт, новый не ставится; после него — снова."""
    queued = []
    monkeypatch.setattr(ThreadPool, "submit", lambda self, fn, *args: queued.append((fn, args)))
    c = Connections(lambda *a: None)
    api = SimpleNamespace(connections=lambda: {"connections": []})
    c.poll(api)
    c.poll(api)
    assert len(queued) == 1
    fn, args = queued.pop()
    fn(*args)
    c.poll(api)
    assert len(queued) == 1


def test_store_save_concurrent(tmp_path):
    """Загрузки подписок сохраняют store из нескольких потоков, GUI — из своего."""
    s = Store(tmp_path)
    s.catalog.subscriptions = [Subscription(f"s{i}", f"https://a.example.ru/{i}") for i in range(200)]
    errors = []

    def work():
        try:
            for i in range(30):
                s.catalog.set_servers(f"x{threading.get_ident()}-{i}", [])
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
    loaded = Store(tmp_path)
    loaded.load()
    assert len(loaded.catalog.subscriptions) == 200


def _two_subs(tmp_path, monkeypatch):
    """Контроллер без ядра: подписка s (x, y, z) и ручные серверы (a); 10809 занят другой программой."""
    c = _ctrl(tmp_path, monkeypatch)
    c.subs.add(Subscription("s", "https://a.example.ru/1"))
    sub = c.store.catalog.subscriptions[0]
    c.store.catalog.set_servers(MANUAL, parse_text("trojan://pass@h.com:443#a\n")[0])
    c.store.catalog.set_servers(sub.id, parse_text("trojan://p@x.com:443#x\ntrojan://p@x.com:444#y\n"
                                           "trojan://p@x.com:445#z\n")[0])
    monkeypatch.setattr(ThreadPool, "submit", lambda self, fn, *args: None)
    monkeypatch.setattr(loopback, "port_free", lambda port: port != 10809)
    return c, sub, c.store.catalog.servers_in(MANUAL)[0], *c.store.catalog.servers_in(sub.id)


def test_add_manual_server(tmp_path, monkeypatch):
    """Сервер по ссылке: дописывается в MANUAL, повтор ссылки пропускается, allowInsecure заменяется пином."""
    c = _ctrl(tmp_path, monkeypatch)
    monkeypatch.setattr(ThreadPool, "submit", lambda self, fn, *args: fn(*args))
    monkeypatch.setattr(certpin, "untrusted_sha256", lambda *key: "aa")
    monkeypatch.setattr(c, "sync", lambda: None)
    links = ["vless://u@h.com:443?security=tls&allowInsecure=1#a", "vless://u@h.com:444#b"]
    for link in (*links, links[0]):
        c.subs.add_servers(parse_text(link)[0])
    s = Store(tmp_path)
    s.load()
    a, b = s.catalog.servers_in(MANUAL)
    assert ([a.name, b.name], s.catalog.subscriptions) == (["a", "b"], [])
    assert a.outbound["streamSettings"]["tlsSettings"] == {"pinnedPeerCertSha256": "aa"}
    c.subs.remove_manual_server(a.id)
    assert [x.name for x in c.store.catalog.servers_in(MANUAL)] == ["b"]


def test_add_manual_concurrent():
    """Добавления из нескольких потоков не теряют серверы друг друга."""
    cat = Catalog()
    servers = parse_text("\n".join(f"trojan://p@h.com:{i}#s{i}" for i in range(1, 401)))[0]
    start = threading.Barrier(4)

    def work(part: list[Server]) -> None:
        start.wait()
        for s in part:
            cat.add_manual([s])
    threads = [threading.Thread(target=work, args=(servers[i::4],)) for i in range(4)]
    interval = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    try:
        for th in threads:
            th.start()
        for th in threads:
            th.join()
    finally:
        sys.setswitchinterval(interval)
    assert {s.id for s in cat.servers_in(MANUAL)} == {s.id for s in servers}


def test_connect_free_slot(tmp_path, monkeypatch):
    """Клик по серверу: свободный слот выбранной группы, закреплённый — только рабочий; «Вернуть» — шаг назад."""
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    assert c.groups.connect(x) is None                                # групп нет — новая со свободным портом, включена
    (g,) = c.store.groups
    assert (g.name, g.pinned, g.free.server_id, g.working, g.port, g.enabled) == ("x", [], x.id, x.id, 10808, True)
    assert c.store.selected_group() is g

    change = c.groups.connect(y)                                      # прежний свободный уходит
    assert (g.free.server_id, c.store.catalog.resolve(g)) == (y.id, y) and (change.old_name, change.new_name) == ("x", "y")
    assert c.groups.connect(y) is None                                # он уже свободный — ничего не заменено
    c.groups.pin(g.id)                                                # булавка: в закреплённые, слот пуст, рабочий тот же
    assert ([r.server_id for r in g.pinned], g.free, g.working) == ([y.id], None, y.id)
    assert c.groups.connect(z) is None                                # слот был пуст — заменять нечего
    assert (g.free.server_id, g.working) == (z.id, y.id)              # рабочий закреплённый — не переключается
    c.groups.connect(y)                                               # закреплённый: только рабочий, свободный не меняется
    assert (g.free.server_id, g.working) == (z.id, y.id)
    c.groups.connect(z)
    c1 = c.groups.connect(x)
    c2 = c.groups.connect(a)                                          # быстрые клики: в слоте последний
    assert g.free.server_id == a.id
    c.groups.revert_free(c2)                                          # «Вернуть» откатывает на один шаг
    assert (g.free.server_id, g.working) == (x.id, x.id)
    c.groups.revert_free(c1)
    assert (g.free.server_id, g.working) == (z.id, z.id)

    other = c.groups.add("g")                                   # новая пустая группа выбрана, со свободным портом
    assert (other.port, c.store.selected_group()) == (10810, other)  # 10809 занят другой программой
    c.groups.connect(x)
    assert (other.free.server_id, other.enabled) == (x.id, True)

    change = c.groups.set_free(g.id, x)                               # выбор в карточке: не выбранная группа
    assert (g.free.server_id, g.working, c.store.selected_group()) == (x.id, x.id, g)
    assert (change.old_name, change.new_name) == ("z", "x")


def test_same_link_in_two_subs(tmp_path, monkeypatch):
    """Одна ссылка в двух подписках — два сервера с разными id: оба закрепляются, рабочим выбирается каждый."""
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    c.store.catalog.subscriptions.append(Subscription("t", "https://b.example.ru/1", id="t"))
    c.store.catalog.set_servers("t", parse_text(f"{x.raw}\n")[0])
    (x2,) = c.store.catalog.servers_in("t")
    assert x2.id != x.id and Server.from_dict(x2.to_dict()).id == x2.id
    g = c.groups.add("g")
    c.groups.add_pinned(g.id, x)
    c.groups.add_pinned(g.id, x2)
    assert [r.sub_id for r in g.pinned] == [sub.id, "t"]
    c.groups.pick(g.id, x2.id)
    assert c.store.catalog.resolve(g) is x2


def test_pins(tmp_path, monkeypatch):
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    g = c.groups.add("g")
    for s in (x, y):
        c.groups.add_pinned(g.id, s)                                  # «Добавить сервер»: в конец закреплённых
    assert ([r.server_id for r in g.pinned], g.working) == ([x.id, y.id], x.id)
    c.groups.connect(z)
    c.groups.pick(g.id, x.id)                                         # клик по закреплённому в карточке
    assert (g.working, g.free.server_id) == (x.id, z.id)
    c.groups.unpin(g.id, y.id)                                        # в свободный, свободный — на его место
    assert ([r.server_id for r in g.pinned], g.free.server_id, g.working) == ([x.id, z.id], y.id, x.id)
    c.groups.remove_server(g.id, z.id)
    c.groups.unpin(g.id, x.id)
    assert ([r.server_id for r in g.pinned], g.free.server_id, g.working) == ([y.id], x.id, x.id)
    c.groups.remove_server(g.id, y.id)
    c.groups.pin(g.id)
    c.groups.unpin(g.id, x.id)                                        # слот пуст — просто переходит в него
    assert (g.pinned, g.free.server_id, g.working) == ([], x.id, x.id)
    c.groups.add_pinned(g.id, x)                                      # свободный — закрепляется
    assert ([r.server_id for r in g.pinned], g.free) == ([x.id], None)
    c.groups.add_pinned(g.id, y)
    c.groups.connect(z)
    c.groups.remove_server(g.id, z.id)                            # рабочий убран — первый закреплённый
    assert (g.free, g.working) == (None, x.id)
    c.groups.remove_server(g.id, x.id)
    assert g.working == y.id
    c.groups.remove_server(g.id, y.id)                            # серверов нет: рабочего нет, включение недоступно
    c.groups.set_enabled(g.id, True)
    assert (g.refs, g.working, g.enabled) == ([], "", False)

    g2 = c.groups.add("g")
    assert g2.name == "g (2)"
    c.groups.add_pinned(g2.id, x)
    c.groups.add_pinned(g.id, x)                                      # один сервер в двух группах
    c.groups.connect(a)
    c.subs.remove(sub.id)                              # серверы подписки уходят, группы остаются
    assert [r.server_id for r in g2.refs] == [a.id] and g2.working == a.id and not g.refs


def test_locked(tmp_path, monkeypatch):
    """Замок: серверы и рабочий заблокированной группы не меняются, кроме нового закреплённого; порт и включение —
    меняются; сохраняется."""
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    g = c.groups.new(x)
    c.groups.add_pinned(g.id, y)
    change = c.groups.connect(z)
    c.groups.set_locked(g.id, True)
    before = ([r.server_id for r in g.pinned], g.free.server_id, g.working)
    assert c.groups.connect(a) is None and c.groups.set_free(g.id, a) is None
    c.groups.revert_free(change)
    c.groups.pick(g.id, y.id)
    c.groups.pin(g.id)
    c.groups.unpin(g.id, y.id)
    c.groups.remove_server(g.id, z.id)
    c.pings.ms[y.id] = 10
    c.probe.choose_fastest(g.id)
    assert ([r.server_id for r in g.pinned], g.free.server_id, g.working) == before
    c.groups.add_pinned(g.id, a)                                      # «Копировать в группу»: рабочий тот же
    assert ([r.server_id for r in g.pinned], g.free.server_id, g.working) == (before[0] + [a.id], *before[1:])
    c.groups.set_enabled(g.id, False)
    assert c.groups.set_port(g.id, 2000) == "" and (g.port, g.enabled) == (2000, False)
    _saved(c)
    s = Store(tmp_path)
    s.load()
    assert s.groups.get(g.id).locked
    c.groups.set_locked(g.id, False)
    c.groups.pick(g.id, y.id)
    assert g.working == y.id


def test_to_free(tmp_path, monkeypatch):
    """Стрелка строки сервера: в свободный слот, выбор не меняется; у заблокированной рабочий тот же."""
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    g, h = c.groups.new(x), c.groups.add("h")
    change = c.groups.to_free(g.id, y)                                # как клик: свободный и рабочий — y
    assert (g.free.server_id, g.working, c.store.selected_group()) == (y.id, y.id, h)
    assert (change.old_name, change.new_name) == ("x", "y")
    assert c.groups.to_free(g.id, y) is None and g.free.server_id == y.id   # уже в группе — ничего
    c.groups.set_locked(g.id, True)
    assert c.groups.to_free(g.id, z) is None                          # рабочий свободный y закрепляется
    assert ([r.server_id for r in g.pinned], g.free.server_id, g.working) == ([y.id], z.id, y.id)
    c.groups.to_free(g.id, a)                                         # рабочий закреплённый — прежний свободный уходит
    assert ([r.server_id for r in g.pinned], g.free.server_id, g.working) == ([y.id], a.id, y.id)
    c.groups.set_locked(h.id, True)
    c.groups.to_free(h.id, x)                                         # у группы без рабочего — рабочий
    assert (h.free.server_id, h.working) == (x.id, x.id)


def test_ports(tmp_path, monkeypatch):
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    g = c.groups.new(x)
    g2 = c.groups.new(y)
    assert (g.port, g2.port) == (10808, 10810)
    assert c.groups.set_port(g.id, 10810) == "порт 10810 уже у группы «y»"
    assert c.groups.set_port(g.id, 70000) == "порт должен быть от 1024 до 65535"
    assert c.groups.set_port(g.id, 80) == "порт должен быть от 1024 до 65535"
    assert c.groups.set_port(g.id, 0) == "порт должен быть от 1024 до 65535"
    assert g.port == 10808                                     # ошибка — ничего не меняется
    assert c.groups.set_port(g.id, 2000) == ""
    assert (g.port, g.enabled) == (2000, True)
    g3 = c.groups.add("p")
    c.groups.set_all(True)                                            # группы без сервера не включаются
    assert (g.enabled, g2.enabled, g3.enabled) == (True, True, False)
    c.groups.remove(g3.id)
    c.groups.set_enabled(g2.id, False)
    c.groups.set_all(False)
    c.groups.set_all(False)                                           # повторное выключение помнит прежние
    assert (g.enabled, g2.enabled, g.resume, g2.resume) == (False, False, True, False)
    c.groups.set_all(True)                                            # включаются только бывшие включёнными
    assert (g.enabled, g2.enabled, g.resume) == (True, False, False)
    assert c.groups.set_port(g2.id, 10811) == "" and g2.port == 10811
    c.groups.remove(g2.id)
    assert free_port(c.store) == 10808                                # наибольший порт ушёл — снова с первого


def test_power_keeps_port(tmp_path, monkeypatch):
    """Выключение и включение группы (и «Выключить все») номер порта не меняют; выключенная держит его за собой."""
    c, g, _ = _routing_ctrl(tmp_path, monkeypatch, hub_stub=False)
    _Core(c.ports)
    fronts = _Fronts(c.ports)
    for off, on in ((lambda: c.groups.set_enabled(g.id, False), lambda: c.groups.set_enabled(g.id, True)),
                    (lambda: c.groups.set_all(False), lambda: c.groups.set_all(True))):
        off()
        assert (g.port, g.enabled, fronts.specs) == (10808, False, {}) and free_port(c.store) > 10808
        on()
        assert (g.port, g.enabled, list(fronts.specs)) == (10808, True, [10808])


def test_release_port(tmp_path, monkeypatch):
    """«Освободить порт»: группа работает без порта, включение его не назначает; «Вернуть» — прежний, если он не
    у другой группы; «Включить локальный прокси» — свободный, группа под приложения становится обычной."""
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    g = c.groups.new(x)
    assert c.groups.open_port(g.id) == 0 and c.groups.release_port(g.id) == 10808
    assert (g.port, g.enabled) == (0, True) and c.groups.release_port(g.id) == 0
    c.groups.set_enabled(g.id, False)
    c.groups.set_enabled(g.id, True)
    assert (g.port, g.enabled) == (0, True)
    assert c.groups.revert_port(g.id, 10808) == "" and g.port == 10808
    c.groups.release_port(g.id)
    other = c.groups.new(y)
    assert other.port == 10808 and "10808" in c.groups.revert_port(g.id, 10808) and g.port == 0
    c.rules.save(Rule("tg", ["tg.exe"]))
    c.apps.move_to_server([c.store.rules[0].id], z)
    auto = c.store.server_group(z)
    assert auto.auto_port and auto.port == 0 and auto.enabled
    assert c.groups.open_port(auto.id) == auto.port == 10810 and not auto.auto_port


def test_group_without_port(tmp_path, monkeypatch):
    """Группа без порта: сервер и правила приложений в ядре, переднего процесса нет; запросы программы — через
    временный. Смена порта сервер группы в ядре не трогает."""
    c, g, _ = _routing_ctrl(tmp_path, monkeypatch, hub_stub=False)
    core, fronts = _Core(c.ports), _Fronts(c.ports)
    c.rules.save(Rule("claude", ["claude.exe"], action=GROUP, group_id=g.id))
    fragment = core.live[g.id]
    c.groups.release_port(g.id)
    assert fronts.specs == {} and core.live[g.id] is fragment and c.ports.group_up(g) and _verdicts(c) == [g.id]
    assert c.ports.serving() == {}
    with c.ports.open(g) as port:
        assert port == 50000
    (spec,) = fronts.temporary_specs
    assert spec.user_id == loopback.user_id(c.ports.secret, f"port-{g.id}") and spec.listen == loopback.HOST
    c.groups.open_port(g.id)
    assert list(fronts.specs) == [g.port] and core.live[g.id] is fragment and not any(fronts.restarted)
    with c.ports.open(g) as port:
        assert port == g.port


def test_rename_and_remove_selected(tmp_path, monkeypatch):
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    g, g2 = c.groups.new(x), c.groups.new(y)
    assert c.groups.rename(g.id, "  ") == "введите название"
    assert c.groups.rename(g.id, " y ") == "группа «y» уже есть"
    assert c.groups.rename(g.id, " y2 ") == "" and g.name == "y2"
    assert c.groups.rename(g.id, "y2") == ""                    # своё же имя
    assert c.store.selected == g2.id
    c.groups.select("")                                         # выбора нет: клик ничего не меняет
    assert c.store.selected_group() is None and c.groups.connect(z) is None
    assert len(c.store.groups) == 2 and g.free.server_id == x.id and g2.free.server_id == y.id
    c.groups.select(g2.id)
    c.groups.remove(g2.id)                                      # выбранной становится первая оставшаяся
    assert c.store.selected == g.id
    c.groups.remove(g.id)
    assert c.store.selected == ""


def test_choose_fastest(tmp_path, monkeypatch):
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    g = c.groups.new(x)
    for s in (y, z):
        c.groups.add_pinned(g.id, s)
    c.pings.ms.update({x.id: None, y.id: 120, z.id: 80})
    c.probe.choose_fastest(g.id)
    assert g.working == z.id
    c.pings.ms.update({y.id: 40, z.id: -1})                    # z ещё проверяется — не в счёт
    c.probe.choose_fastest(g.id)
    assert g.working == y.id
    c.pings.ms.update({x.id: None, y.id: None, z.id: None})    # все недоступны — рабочий прежний
    c.probe.choose_fastest(g.id)
    assert g.working == y.id
    events = _drain(c)
    assert ("info", f"Рабочий: {z.name} · 80 мс") in events and events[-1] == ("error", "Нет доступных серверов")


def test_server_groups(tmp_path, monkeypatch):
    """«Через» → сервер: группа только этого сервера, нет — новая с auto_port; она удаляется с последним правилом,
    пока порт не задан вручную."""
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    manual = c.groups.new(x)
    for name in ("tg", "discord", "steam"):
        c.rules.save(Rule(name, [f"{name}.exe"]))
    tg, discord, steam = c.store.rules
    c.apps.move_to_server([tg.id], y)
    c.apps.move_to_server([discord.id], y)
    gy = c.store.server_group(y)
    assert (gy.name, gy.pinned, gy.free.server_id, gy.working, gy.port, gy.enabled, gy.auto_port) == \
        ("y", [], y.id, y.id, 0, True, True)
    assert c.store.rules.of(gy) == [tg, discord] and c.store.selected_group() is manual  # выбор не меняется
    c.apps.move_to_server([steam.id], x)                       # у x уже есть группа только из него — в неё
    assert c.store.rules.of(manual) == [steam] and len(c.store.groups) == 2
    c.rules.route_direct(tg.id, BLOCK)
    c.rules.route_direct(discord.id, BLOCK)                    # последнее правило ушло — группа удалена
    assert c.store.groups.get(gy.id) is None
    c.rules.remove(steam.id)                                   # группа без auto_port остаётся
    assert c.store.groups == [manual]

    c.apps.move_to_server([tg.id], z)
    gz = c.store.server_group(z)
    assert c.groups.rename(gz.id, "Игры") == "" and gz.auto_port       # имя auto_port не снимает
    assert c.groups.set_port(gz.id, 10900) == "" and not gz.auto_port  # порт задан вручную — группа остаётся
    c.rules.route_direct(tg.id, DIRECT)
    assert c.store.groups.get(gz.id) is gz


def test_server_group_prefers_enabled(tmp_path, monkeypatch):
    """«Через» → сервер: из групп только этого сервера — включённая, иначе первая."""
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    first, second = c.groups.new(x), c.groups.new(x)
    assert c.store.groups[:2] == [second, first]
    c.groups.power(second, False)
    assert c.store.server_group(x) is first
    c.groups.power(first, False)
    assert c.store.server_group(x) is second


def test_move_to_server_swaps_own_group(tmp_path, monkeypatch):
    """«Через» → сервер из группы с auto_port одного сервера, где только это приложение: в ней меняется сервер, имя
    и порт остаются, и при готовой группе сервера; «Вернуть» возвращает сервер; в группе есть другие приложения —
    новая группа."""
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    for name in ("tg", "discord"):
        c.rules.save(Rule(name, [f"{name}.exe"]))
    tg, discord = c.store.rules
    c.apps.move_to_server([tg.id], x)
    g = c.store.server_group(x)
    assert c.groups.rename(g.id, "Телеграм") == ""
    port = g.port
    change = c.apps.move_to_server([tg.id], y)
    assert c.store.groups == [g] and tg.group_id == g.id
    assert (g.name, g.port, g.free.server_id, g.working, g.pinned) == ("Телеграм", port, y.id, y.id, [])
    c.apps.revert(change)
    assert (g.free.server_id, g.working, tg.group_id) == (x.id, x.id, g.id)
    c.apps.move_to_server([discord.id], x)
    c.apps.move_to_server([tg.id], z)
    assert g.free.server_id == x.id and tg.group_id == c.store.server_group(z).id != g.id
    gz = c.store.groups.get(tg.group_id)
    c.apps.move_to_server([tg.id], x)                          # tg — один в gz, у x есть g: сервер меняется в gz
    assert (tg.group_id, gz.free.server_id, len(c.store.groups)) == (gz.id, x.id, 2)
    assert c.apps.move_to_server([tg.id], x) is None


def test_move_apps(tmp_path, monkeypatch):
    """Перенос приложений между группами и в группу сервера, удаление правила приложения, «Вернуть»: одно
    применение на перенос; опустевшая группа с auto_port удаляется, отмена её возвращает."""
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    manual = c.groups.new(a)
    for name in ("tg", "discord", "steam", "zoom"):
        c.rules.save(Rule(name, [f"{name}.exe"]))
    tg, discord, steam, zoom = c.store.rules
    c.apps.move_to_server([tg.id, discord.id], x)
    c.apps.move_to_server([steam.id], y)
    gx, gy = c.store.server_group(x), c.store.server_group(y)
    gx.port, gy.enabled = 10810, False                               # порт — у групп, созданных прежними версиями
    syncs = []
    monkeypatch.setattr(c._ops, "submit", lambda *a: syncs.append(1))   # sync

    assert c.apps.move_apps([steam.id], gy.id) is None               # уже в цели — ничего
    change = c.apps.move_apps([tg.id], gy.id)                    # цель выключена — перенос разрешён, она не меняется
    assert c.store.rules.of(gy) == [tg, steam] and not gy.enabled
    assert c.store.rules.of(gx) == [discord] and len(syncs) == 1
    c.apps.revert(change)
    assert c.store.rules.of(gx) == [tg, discord] and c.store.rules.of(gy) == [steam]

    change = c.apps.move_apps([discord.id, tg.id], manual.id)        # источник опустел и удалён
    assert c.store.groups.get(gx.id) is None and c.store.rules.of(manual) == [tg, discord] and len(syncs) == 3
    assert c.apps.revert(change) == []                               # вернулась с портом и сервером
    gx = c.store.groups.get(gx.id)
    assert (gx.port, c.store.catalog.resolve(gx), c.store.rules.of(gx)) == (10810, x, [tg, discord])
    assert c.store.groups == [gy, gx, manual]                       # новые — первыми, вернулась на своё место

    change = c.apps.move_apps([tg.id, discord.id], manual.id)
    monkeypatch.setattr(loopback, "port_free", lambda port: port not in (10809, 10810))  # прежний порт занят
    (moved,) = c.apps.revert(change)
    gx = c.store.groups.get(gx.id)
    assert moved == (gx, 10810) and gx.port == 10811

    change = c.apps.move_to_server([steam.id, zoom.id], z)           # новая группа z, gy опустела — удалена
    gz = c.store.server_group(z)
    assert c.store.rules.of(gz) == [steam, zoom] and c.store.groups.get(gy.id) is None and gz.enabled
    c.apps.revert(change)                                            # новая удалена, прежняя вернулась
    assert c.store.server_group(z) is None and c.store.rules.of(c.store.groups.get(gy.id)) == [steam]
    assert (zoom.action, zoom.group_id) == (DIRECT, "")
    assert c.apps.move_to_server(["nope"], z) is None and c.store.server_group(z) is None

    change = c.apps.remove_app(steam.id)                             # последнее приложение — группа удалена
    assert c.store.rules.get(steam.id) is None and c.store.groups.get(gy.id) is None
    c.apps.revert(change)                                            # правило и группа на прежних местах
    assert c.store.rules == [tg, discord, steam, zoom] and c.store.rules.of(c.store.groups.get(gy.id)) == [steam]
    assert c.apps.remove_app(OTHERS) is None and c.apps.remove_app(zoom.id) is None  # «Все остальные», не группа
    c.apps.move_apps([discord.id], manual.id)
    change = c.apps.remove_app(discord.id)                           # группа без auto_port остаётся
    assert c.store.rules.get(discord.id) is None and c.store.groups.get(manual.id)
    c.apps.revert(change)
    assert c.store.rules.of(manual) == [discord]


def test_new_app_rule_takes_exes(tmp_path, monkeypatch):
    """«+» группы — новое правило приложений в конце: его exe уходят из других правил, опустевшие удаляются."""
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    g = c.groups.new(x)
    c.rules.save(Rule("tg", ["C:\\Apps\\Telegram.exe"], enabled=False))
    c.rules.save(Rule("chat", ["slack.exe", "zoom.exe"]))
    c.rules.save(Rule("web", domains=["zoom.us"]))
    web, tg, chat = c.store.rules
    c.apps.move_to_server([chat.id], y)
    new = Rule("", ["telegram.exe", "zoom.exe"], action=GROUP, group_id=g.id)
    c.rules.save(new)
    assert c.store.rules == [web, chat, new] and chat.processes == ["slack.exe"]
    assert c.store.rules.bindings() == {"slack.exe": chat.group_id, "telegram.exe": g.id, "zoom.exe": g.id}
    assert c.store.apps["telegram.exe"] == "C:\\Apps\\Telegram.exe"
    steam = Rule("", ["steam.exe", "slack.exe"], action=GROUP, group_id=g.id)
    c.rules.save(steam)                                          # chat опустело — удалено, его группа y тоже
    assert c.store.rules == [web, new, steam] and c.store.server_group(y) is None
    assert c.store.rules.apps_in(g) == [new, steam]


def test_rules_from_connections(tmp_path, monkeypatch):
    """«Соединения»: своё правило приложения (app_rule) и правило для хоста — первым (add_site_first)."""
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    c.rules.save(Rule("web", domains=["example.com"]))
    c.rules.save(Rule("tg", ["telegram.exe"], action=BLOCK, enabled=False))
    web, tg = c.store.rules
    own = c.store.rules.own
    assert own("firefox.exe") is None and own("TELEGRAM.exe") is tg and own("x.exe") is None
    assert c.rules.app_rule("telegram.exe") is tg and tg.enabled and tg.action == BLOCK
    ff = c.rules.app_rule("firefox.exe", "C:\\Apps\\firefox.exe")
    assert c.store.rules == [web, tg, ff] and ff.action == DIRECT and c.store.apps["firefox.exe"]
    c.apps.move_to_server([ff.id], y)
    host = Rule("", domains=["claude.ai"], action=DIRECT)
    c.rules.add_site_first(host)
    other = Rule("", ip_cidr=["1.2.3.4/32"], action=BLOCK)
    c.rules.add_site_first(other)
    assert c.store.rules == [other, host, web, tg, ff]
    _saved(c)
    s = Store(tmp_path)
    s.load()
    assert [r.id for r in s.rules] == [other.id, host.id, web.id, tg.id, ff.id]
    assert s.rules[4].group_id == c.store.server_group(y).id and s.rules[3].enabled


def test_bound_apps(tmp_path, monkeypatch):
    """Привязка приложения к группе — первое включённое правило приложения с действием «группа»; пути exe
    правил — в известных приложениях."""
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    g, h = c.groups.new(x), c.groups.new(y)
    c.rules.save(Rule("off", ["skype.exe"], action=GROUP, group_id=h.id, enabled=False))
    c.rules.save(Rule("chat", ["slack.exe", "C:\\Apps\\Zoom.exe"], action=GROUP, group_id=h.id))
    c.rules.save(Rule("web", ["firefox.exe"], action=GROUP, group_id=g.id))
    c.rules.save(Rule("direct", ["curl.exe"]))
    off, chat, web, direct = c.store.rules
    assert c.store.rules.bindings() == {"slack.exe": h.id, "zoom.exe": h.id, "firefox.exe": g.id}
    assert c.store.rules.apps_of(h.id) == ["slack.exe", "zoom.exe"] and c.store.rules.apps_of(g.id) == ["firefox.exe"]
    assert c.store.apps["zoom.exe"] == "C:\\Apps\\Zoom.exe" and c.store.apps["skype.exe"] == ""
    _saved(c)
    s = Store(tmp_path)
    s.load()
    assert s.apps["zoom.exe"] == "C:\\Apps\\Zoom.exe"


def test_server_keeps_id_on_update(tmp_path, monkeypatch):
    """Подписка переименовала серверы и сменила транспорт: id прежние, ссылки группы и рабочий не меняются."""
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    g = c.groups.new(y)
    c.groups.add_pinned(g.id, x)
    new = "trojan://p@x.com:443?type=ws#x-new\ntrojan://p@x.com:444?type=ws#y-new\n"
    c.store.set_servers(sub.id, parse_text(new)[0])
    x2, y2 = c.store.catalog.servers_in(sub.id)
    assert (x2.id, y2.id) == (x.id, y.id) and x2.raw != x.raw
    assert c.store.catalog.resolve(g) is y2 and [s.name for s in c.store.catalog.servers_of(g)] == ["x-new", "y-new"]
    assert g.working == y.id and g.free.name == "y-new"
    c.store.set_servers(sub.id, parse_text("trojan://p@x.com:445#z\n")[0])   # пропали оба, рабочий остаётся
    assert c.store.catalog.resolve(g) is y2 and y2.gone and c.store.catalog.find(g.pinned[0]) is None
    assert [s.name for s in c.store.catalog.servers_in(sub.id)] == ["z"]      # в списке подписки его нет
    _saved(c)
    s = Store(tmp_path)
    s.load()
    assert s.catalog.resolve(s.groups[0]).gone
    c.store.set_servers(sub.id, parse_text(new)[0])                           # вернулся
    assert not c.store.catalog.resolve(g).gone and g.working == y.id
    assert [x.name for x in c.store.set_servers(sub.id, parse_text("trojan://p@x.com:445#z\n")[0])] == ["y-new"]
    g.working = ""
    c.store.set_servers(sub.id, parse_text("trojan://p@x.com:445#z\n")[0])   # не рабочий — больше не нужен
    assert c.store.catalog.find(g.free) is None


def test_view_persists_and_old_file_reads(tmp_path, monkeypatch):
    """Файл без вида окна и времени загрузки подписки читается без сброса: новые поля — по умолчанию."""
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"version": 2, "subscriptions": [{"name": "a", "url": "https://a/1", "id": "s1"}],
                                "groups": [{"name": "g", "id": "g1"}]}), "utf-8")
    s = Store(tmp_path)
    s.load()
    assert s.catalog.subscriptions[0].updated == 0 and s.view.grouping == "sub"
    c = Controller(s)
    c.set_view(grouping="country", sort="ping", alive=True)
    c.set_collapsed("country:DE", True)
    _saved(c)
    s2 = Store(tmp_path)
    s2.load()
    assert (s2.view.grouping, s2.view.sort, s2.view.alive) == ("country", "ping", True)


def test_saves_batched(tmp_path, monkeypatch):
    """Изменения из интерфейса подряд — одна запись state.json, в фоне; закрытие пишет сразу."""
    c = Controller(Store(tmp_path))
    gate, writes = threading.Event(), []
    monkeypatch.setattr(controller.time, "sleep", lambda _s: gate.wait(5))
    monkeypatch.setattr(c.store, "save", lambda: writes.append(c.store.view.sort))   # не записи прежних тестов
    c.set_view(sort="ping")
    c.set_collapsed("country:DE", True)
    c.set_view(sort="name")
    assert writes == []
    gate.set()
    c._saves.submit(lambda: None).result()   # пул save однопоточный: запись уже прошла
    assert writes == ["name"]
    c.set_view(sort="ping")
    c.close()
    assert writes == ["name", "ping"]


def test_store_creates_state_dir(tmp_path):
    """Каталог состояния есть сразу: applog открывает в нём лог до первого сохранения."""
    s = Store(tmp_path / "a" / "b")
    assert s.log.parent.is_dir() and s.log.parent == s.path.parent



def test_ports_and_hub_users_in_one_push(tmp_path, monkeypatch):
    """Порты и пользователи хаба — одним apply ядра; сервер не поднялся — план пересчитывается, слот уходит без
    пользователя."""
    c, g, _ = _routing_ctrl(tmp_path, monkeypatch, hub_stub=False)
    rejected = set()

    def on_apply(frags):
        for group in rejected & set(frags):
            c.ports._on_core("server", {"group": group, "ok": False, "detail": "bad",
                                        "error": "xray не принял конфиг сервера"})
            core.live.pop(group)

    core, _ = _Core(c.ports, on_apply), _Fronts(c.ports)
    c.rules.save(Rule("claude", ["claude.exe"], action=GROUP, group_id=g.id))
    frags, users = core.applied[-1]
    assert len(core.applied) == 1 and g.id in frags and users == {f"port-{g.id}": g.id, "slot-1": g.id}
    assert _verdicts(c) == [g.id]

    c.ports.restart(c.store.settings)
    core, _ = _Core(c.ports, on_apply), _Fronts(c.ports)
    rejected.add(g.id)
    c.sync()
    assert len(core.applied) == 2 and core.applied[-1][1] == {f"port-{g.id}": g.id}
    assert _verdicts(c) == [BLOCK]


def test_port_rules_without_tun(tmp_path, monkeypatch):
    """Правила адресов и сетей с via_ports — правила портов в xray, при выключенной маршрутизации тоже; цель —
    по состоянию группы."""
    c, g, _ = _routing_ctrl(tmp_path, monkeypatch, hub_stub=False)
    c.store.settings.routing_enabled = False
    core, _ = _Core(c.ports), _Fronts(c.ports)
    c.rules.save(Rule("hosts", domains=["x.com"], ports=["443"], action=GROUP, group_id=g.id, via_ports=True))
    c.rules.save(Rule("ip", ip_cidr=["10.0.0.0/8"], action=BLOCK, via_tun=False, via_ports=True))
    c.rules.save(Rule("tun", domains=["z.com"], action=BLOCK))
    c.rules.save(Rule("app", ["a.exe"], action=DIRECT, via_ports=True))
    assert c.routing._planner.current is None
    assert [(r.match, r.target) for r in core.port_rules] == [
        ({"domain": ["domain:x.com"], "port": "443"}, g.id), ({"ip": ["10.0.0.0/8"]}, BLOCK)]


def test_ping_all_once(tmp_path, monkeypatch):
    c = _ctrl(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(c.pings, "check", lambda servers, *args: calls.append(args[2]))
    assert c.probe.ping_all([]) and not c.probe.ping_all([])   # прежний ещё идёт
    calls[0](True)
    assert c.probe.ping_all([]) and len(calls) == 2


def test_refresh_all_once(tmp_path, monkeypatch):
    c = Controller(Store(tmp_path))
    started = []
    monkeypatch.setattr(c._loader._pool, "submit", lambda fn, *args: started.append((fn, args)))
    c.store.catalog.subscriptions[:] = [Subscription("a", "https://a.example.ru/1")]
    assert c.subs.refresh_all() and not c.subs.refresh_all()   # подписка ещё загружается
    c.subs.refresh(c.store.catalog.subscriptions[0].id)
    assert len(started) == 1
    monkeypatch.setattr(c._loader, "_load_servers", lambda sub, auto: None)
    fn, args = started[0]
    fn(*args)
    assert c.subs.refresh_all() and len(started) == 2


def test_move_exe(tmp_path, monkeypatch):
    """Один exe правила нескольких — в своё правило в цели, с условиями исходного, на его месте; «Вернуть» —
    обратно в правило в прежнем порядке."""
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    g = c.groups.new(a)
    c.rules.save(Rule("moba", ["a.exe", "b.exe", "c.exe"], domains=["x.com"], enabled=False))
    (moba,) = c.store.rules
    change = c.apps.move_apps([moba.id], g.id, {moba.id: ["b.exe"]})
    part, rest = c.store.rules
    assert rest is moba and moba.processes == ["a.exe", "c.exe"] and (moba.action, moba.group_id) == (DIRECT, "")
    assert (part.name, part.processes, part.domains, part.enabled) == ("", ["b.exe"], ["x.com"], False)
    assert (part.action, part.group_id) == (GROUP, g.id) and part.domains is not moba.domains
    c.apps.revert(change)
    assert c.store.rules == [moba] and moba.processes == ["a.exe", "b.exe", "c.exe"]
    assert c.apps.move_apps([moba.id], g.id, {moba.id: ["nope.exe"]}) is None
    c.apps.move_apps([moba.id], g.id, {moba.id: []})                     # без exe — правило целиком
    assert c.store.rules.of(g) == [moba] and c.apps.move_apps([moba.id], g.id, {moba.id: ["a.exe"]}) is None  # уже там


def test_move_picked_exes(tmp_path, monkeypatch):
    """Часть exe нескольких правил одним переносом: отмеченные exe правила — вместе в новом правиле, полностью
    отмеченное переносится само; «Вернуть» собирает всё обратно. Часть exe своей группы не меняет её сервер."""
    c, sub, a, x, y, z = _two_subs(tmp_path, monkeypatch)
    g = c.groups.new(a)
    c.rules.save(Rule("ide", ["a.exe", "b.exe", "c.exe"]))
    c.rules.save(Rule("web", ["d.exe", "e.exe"]))
    c.rules.save(Rule("two", ["f.exe", "g.exe"]))
    ide, web, two = c.store.rules
    c.apps.move_to_server([ide.id], x)
    gx = c.store.groups.get(ide.group_id)
    picks = {ide.id: ["a.exe", "c.exe"], web.id: ["d.exe", "e.exe"], two.id: ["g.exe"]}
    change = c.apps.move_apps(list(picks), g.id, picks)
    assert [r.processes for r in c.store.rules.of(g)] == [["a.exe", "c.exe"], ["d.exe", "e.exe"], ["g.exe"]]
    assert web in c.store.rules.of(g) and c.store.rules.of(gx) == [ide] and ide.processes == ["b.exe"]
    c.apps.revert(change)
    assert c.store.rules == [ide, web, two] and not c.store.rules.of(g)
    assert [len(r.processes) for r in c.store.rules] == [3, 2, 2] and c.store.rules.of(gx) == [ide]
    c.apps.move_to_server([ide.id], y, {ide.id: ["b.exe"]})
    assert c.store.catalog.resolve(gx) is x and ide.group_id == gx.id and ide.processes == ["a.exe", "c.exe"]
    assert [r.processes for r in c.store.rules.of(c.store.server_group(y))] == [["b.exe"]]


@pytest.mark.parametrize("platform", ["win32", "linux"])
def test_store_home(tmp_path, monkeypatch, platform):
    """Каталог программы: Windows — у exe, рядом с xray_config и log; иначе — сам каталог состояния."""
    monkeypatch.setattr("sys.platform", platform)
    root = tmp_path / "xray_config"
    s = Store(root)
    assert (s.home, s.log.parent) == ((tmp_path, tmp_path / "log") if platform == "win32" else (root, root))


def test_view_grouping_fallback():
    """Группировки серверов «group» больше нет: из старого state.json — по подписке."""
    from app.state.models import View
    assert View.from_dict({"grouping": "group"}).grouping == "sub"
    assert View.from_dict({"grouping": "country"}).grouping == "country"


def test_group_refs_malformed():
    """pinned не списком и free не словарём (state.json другого формата) — пустые, загрузка не падает."""
    ref = {"sub_id": "s", "server_id": "x"}
    g = Group.from_dict({"name": "g", "pinned": [ref], "free": [ref | {"server_id": "y"}]})
    assert [r.server_id for r in g.pinned] == ["x"] and g.free is None
    assert Group.from_dict({"name": "g", "pinned": None, "free": None}).refs == []
    assert g.ref("x") is g.pinned[0] and g.ref("y") is None


def test_updated_after_uac_denied(tmp_path, monkeypatch):
    """Отказ UAC выключил маршрутизацию; повторный запуск из консоли обновления включает её и сообщает состояние TUN."""
    c = _routing_ctrl(tmp_path, monkeypatch)[0]
    c.tun._on_declined()
    assert c.store.settings.routing_enabled is False
    sent = []
    c.updated(SimpleNamespace(send=lambda running, error: sent.append((running, error))))
    assert c.store.settings.routing_enabled is True
    for state in (State.STARTING, State.FAILED, State.RUNNING):
        c.tun._set_status(Status(state, "причина"))
    assert sent == [(False, ""), (False, "причина"), (True, "")]
