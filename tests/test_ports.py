"""app/services/ports.py: группы и порты → ядро и передние процессы (ядро подменено)."""
import itertools
import json

from app.actions.groups import free_port
from app.services import ports
from app.state.models import GROUP, Group, Rule
from common import loopback
from common.parser.models import Server
from engine.routing.plan import BLOCK, DIRECT
from fakes import FakeCore, FakeFronts, servers, verdicts
from gui.pages.groups.shared import proxy_url


def _want(by_port: dict[int, Server]) -> list[tuple[Group, Server]]:
    """Ports.apply: порт → сервер; id группы — её порт."""
    return [(Group(str(port), port=port, enabled=True, id=port), srv) for port, srv in by_port.items()]


def test_push_restarts_switched_fronts(ctrl):
    """Ядро сменило сервер порта — передний процесс порта перезапускается; порт пропал — передний останавливается,
    ошибка переднего снимается; порты без серверов — ядро останавливается."""
    p = ctrl.ports
    core, fronts = FakeCore(p), FakeFronts(p)
    trojan = servers("trojan://pass@h.com:443#a", "trojan://pass@h.com:444#b")
    p.apply(_want({1: trojan[0], 2: trojan[0]}), "0.0.0.0")
    p.push()
    assert fronts.restarted == [set()]
    spec = fronts.specs[1]
    assert (spec.listen, spec.hub_port) == ("0.0.0.0", 20001) and spec.user_id == loopback.user_id(p.secret, "port-1")
    p.apply(_want({1: trojan[1], 2: trojan[0]}), "0.0.0.0")
    p.push()
    assert fronts.restarted[-1] == {1}
    p._front_errors[2] = "порт занят другой программой"
    p.apply(_want({1: trojan[1]}), "0.0.0.0")
    p.push()
    assert set(fronts.specs) == {1} and not p._front_errors and core.applied[-1][1] == {"port-1": 1, "app-1": 1}
    p.apply(_want({}), "0.0.0.0")
    p.push()
    assert core.live == {} and fronts.specs == {}


def test_port_password(ctrl, monkeypatch):
    """Пароль портов: передним процессам, запросам программы и в скопированный адрес; основной xray не меняется."""
    monkeypatch.setattr(loopback, "port_headers", {})
    core, fronts = FakeCore(ctrl.ports), FakeFronts(ctrl.ports)
    srv = servers("trojan://pass@h.com:443#a")[0]
    ctrl.ports.apply(_want({1: srv}), loopback.HOST)
    ctrl.ports.push()
    assert fronts.specs[1].auth is None and loopback.port_headers == {}
    live = core.live[1]
    ctrl.ports.apply(_want({1: srv}), loopback.HOST, ("me", "a@b"))
    ctrl.ports.push()
    assert not any(fronts.restarted) and core.live[1] is live
    assert fronts.specs[1].auth == ("me", "a@b") and "Proxy-Authorization" in loopback.port_headers
    g = Group("g", port=1)
    assert proxy_url(ctrl, g, "http") == "http://127.0.0.1:1"
    ctrl.store.settings.port_password = "a@b"
    assert proxy_url(ctrl, g, "http") == "http://xrayhub:a%40b@127.0.0.1:1"


def test_power_keeps_port(routed_core):
    """Выключение и включение группы (и «Выключить все») номер порта не меняют; выключенная держит его за собой."""
    c, g, _, _, fronts = routed_core
    for off, on in ((lambda: c.groups.set_enabled(g.id, False), lambda: c.groups.set_enabled(g.id, True)),
                    (lambda: c.groups.set_all(False), lambda: c.groups.set_all(True))):
        off()
        assert (g.port, g.enabled, fronts.specs) == (10808, False, {}) and free_port(c.store) > 10808
        on()
        assert (g.port, g.enabled, list(fronts.specs)) == (10808, True, [10808])


def test_group_without_port(routed_core):
    """Группа без порта: сервер и правила приложений в ядре, переднего процесса нет; запросы программы — через
    временный. Смена порта сервер группы в ядре не трогает."""
    c, g, _, core, fronts = routed_core
    c.rules.save(Rule("claude", ["claude.exe"], action=GROUP, group_id=g.id))
    fragment = core.live[g.id]
    c.groups.release_port(g.id)
    assert fronts.specs == {} and core.live[g.id] is fragment and c.ports.group_up(g) and verdicts(c) == [g.id]
    assert c.ports.serving() == {}
    with c.ports.open(g) as port:
        assert port == 50000
    (spec,) = fronts.temporary_specs
    assert spec.user_id == loopback.user_id(c.ports.secret, f"port-{g.id}") and spec.listen == loopback.HOST
    c.groups.open_port(g.id)
    assert list(fronts.specs) == [g.port] and core.live[g.id] is fragment and not any(fronts.restarted)
    with c.ports.open(g) as port:
        assert port == g.port


def test_ports_and_hub_users_in_one_push(routed_core):
    """Порты и пользователи хаба — одним apply ядра, правила приложений его не трогают; сервер не поднялся — у правила
    другая цель."""
    c, g, _, core, _ = routed_core
    rejected = set()

    def on_apply(frags):
        for group in rejected & set(frags):
            c.ports._on_core("server", {"group": group, "ok": False, "detail": "bad",
                                        "error": "xray не принял конфиг сервера"})
            core.live.pop(group)

    core.on_apply = on_apply
    c.rules.save(Rule("claude", ["claude.exe"], action=GROUP, group_id=g.id))
    frags, users = core.applied[-1]
    assert len(core.applied) == 1 and g.id in frags and users == {f"port-{g.id}": g.id, f"app-{g.id}": g.id}
    assert verdicts(c) == [g.id]

    c.ports.restart("xray", c.store.settings)
    core, _ = FakeCore(c.ports, on_apply), FakeFronts(c.ports)
    rejected.add(g.id)
    c.sync()
    assert len(core.applied) == 1
    assert verdicts(c) == [BLOCK]


def test_port_rules_without_tun(routed_core):
    """Правила адресов и сетей с via_ports — правила портов в xray, при выключенной маршрутизации тоже; цель —
    по состоянию группы."""
    c, g, applied, core, _ = routed_core
    c.store.settings.routing_enabled = False
    c.rules.save(Rule("hosts", domains=["x.com"], ports=["443"], action=GROUP, group_id=g.id, via_ports=True))
    c.rules.save(Rule("ip", ip_cidr=["10.0.0.0/8"], action=BLOCK, via_tun=False, via_ports=True))
    c.rules.save(Rule("tun", domains=["z.com"], action=BLOCK))
    c.rules.save(Rule("app", ["a.exe"], action=DIRECT, via_ports=True))
    assert applied[-1] is None
    assert [(r.match, r.target) for r in core.port_rules] == [
        ({"domain": ["domain:x.com"], "port": "443"}, g.id), ({"ip": ["10.0.0.0/8"]}, BLOCK)]


def test_port_key():
    """Порт переключается, только когда меняется то, что уходит в ядро: не имя, но пин сертификата."""
    gen = itertools.count(1)

    def plan(srv, prev):
        srv.id = "s1"
        return ports._plan({1080: srv}, prev, gen)[0]

    first = plan(servers("vless://u@h.com:443?security=tls#DE 10GB")[0], {})
    renamed = plan(servers("vless://u@h.com:443?security=tls#DE 9GB")[0], first)
    assert renamed[1080] is first[1080]
    srv = servers("vless://u@h.com:443?security=tls#DE 9GB")[0]
    srv.outbound["streamSettings"]["tlsSettings"]["pinnedPeerCertSha256"] = "aa"
    assert plan(srv, renamed)[1080] is not first[1080]
    cfg = {"remarks": "a", "meta": {"serverDescription": "1"}, "outbounds": [
        {"protocol": "trojan", "tag": "p", "settings": {"servers": [{"address": "h", "port": 1, "password": "p"}]}}]}
    a = plan(servers(json.dumps([cfg]))[0], {})
    assert plan(servers(json.dumps([cfg | {"remarks": "b", "meta": {}}]))[0], a)[1080] is a[1080]
