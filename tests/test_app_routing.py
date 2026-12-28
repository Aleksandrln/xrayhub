"""Правила и состояние групп → то, что получает роутер (роутер подменён); включение маршрутизации."""
from dataclasses import replace
from types import SimpleNamespace

from app.services import tun
from app.state.catalog import MANUAL, Catalog
from app.state.models import GROUP, OTHERS, Rule
from common import loopback
from engine import exes
from engine.routing.plan import BLOCK, DIRECT
from engine.status import State, Status
from fakes import LOADED, drain, loaded, others_verdict, servers, verdicts


def test_rule_target_follows_port_state(routed):
    c, g, applied = routed
    c.rules.set_on_port_down(DIRECT)
    c.rules.save(Rule("claude", ["claude.exe"], action=GROUP, group_id=g.id))
    c.rules.save(Rule("torrent", ["qbittorrent.exe"], action=BLOCK))
    c.rules.save(Rule("off", ["x.exe"], enabled=False))
    assert verdicts(c) == [DIRECT, BLOCK]                                             # порт не поднят
    assert applied[-1]["protect"] == ["my-xray", exes.exe_name("xray")]

    c.ports._loaded[g.id] = LOADED                          # сервер передан ядру
    c.ports._titles[g.id] = "ssh"
    c.routing.sync()
    assert verdicts(c) == [g.id, BLOCK]
    assert applied[-1]["groups"] == {
        g.id: {"name": "ssh", "user": loopback.user_id(c.ports.secret, f"app-{g.id}"), "rev": 1}}
    c.ports._front_errors[10808] = "порт занят другой программой"                    # приложения — мимо порта
    c.routing.sync()
    assert verdicts(c)[0] == g.id
    c.ports.errors[g.id] = "xray не принял конфиг сервера"
    c.routing.sync()
    assert verdicts(c)[0] == DIRECT

    del c.ports.errors[g.id]
    c.groups.power(g, False)                            # группа выключена — правило пропускается, как выключенное
    c.routing.sync()
    assert verdicts(c) == [BLOCK]
    c.groups.power(g, True)
    c.store.rules[0].group_id = "nope"                                                  # группы нет
    c.routing.sync()
    assert verdicts(c)[0] == DIRECT
    c.store.rules[0].group_id = g.id
    c.groups.remove(g.id)                                       # приложения группы — в «Все остальные»
    assert [r.name for r in c.store.rules] == ["torrent", "off"]
    assert verdicts(c) == [BLOCK]
    c.rules.save(Rule("ports only", domains=["x.com"], via_tun=False, via_ports=True))       # не для TUN
    assert verdicts(c) == [BLOCK]


def test_children(routed):
    """Потомкам — правило предка, если у него флажок (у нового правила он есть). Недействующее правило (выключено
    или его группа) роутер не получает: его приложение наследует правило предка."""
    c, g, applied = routed
    c.rules.save(Rule("steam", ["steam"], action=DIRECT))
    c.rules.save(Rule("game", ["game"], action=GROUP, group_id=g.id, children=False))

    def rules() -> list[tuple]:
        return [(r["apps"], r["children"]) for r in applied[-1]["rules"]]

    assert rules() == [(["steam"], True), (["game"], False)]
    assert not applied[-1]["rules"][1]["obey"]
    c.rules.save(replace(c.store.rules[1], obey=True))
    assert [r["obey"] for r in applied[-1]["rules"]] == [False, True]
    c.groups.power(g, False)
    c.routing.sync()
    assert rules() == [(["steam"], True)]
    c.groups.power(g, True)
    c.rules.set_enabled(c.store.rules[1].id, False)
    assert rules() == [(["steam"], True)]
    c.rules.save(replace(c.store.rules[0], children=False))
    assert rules() == [(["steam"], False)]


def test_others_through_group(routed, tmp_path):
    c, g, applied = routed
    others = c.store.rules.others
    c.rules.route_to_group(OTHERS, g.id)
    assert others_verdict(c) == BLOCK
    c.rules.set_on_port_down(DIRECT)                                                 # порт не поднят
    assert others_verdict(c) == DIRECT
    c.ports._loaded[g.id] = LOADED
    c.routing.sync()
    assert others_verdict(c) == g.id
    others.enabled = False                                    # из прежней версии: при загрузке включается
    c.store.save()
    s = loaded(tmp_path)
    assert (s.rules.others.action, s.rules.others.group_id, s.settings.on_port_down) == (GROUP, g.id, DIRECT)
    assert s.rules.others.enabled

    (srv,) = c.store.catalog.servers_in(MANUAL)
    assert c.apps.move_to_server({OTHERS: []}, srv) is None   # «Через» → сервер: группа только из него — g, уже там
    c.groups.remove(g.id)                                     # группы нет — «Если порт остановлен»
    assert (others.action, others.group_id) == (DIRECT, "")
    c.apps.move_to_server({OTHERS: []}, srv)                  # новая группа сервера держится на «Все остальные»
    auto = c.store.server_group(srv)
    assert auto.auto_port and c.store.rules.of(auto) == [others]

    change = c.apps.move_others(BLOCK)                        # из группы — в «Блокировать», группа опустела
    assert (others.action, others.group_id) == (BLOCK, "") and not c.store.groups.get(auto.id)
    assert others_verdict(c) == BLOCK and c.apps.move_others(DIRECT) is None
    c.apps.revert(change)
    assert (others.action, others.group_id) == (GROUP, auto.id) and c.store.groups.get(auto.id)


def test_core_failed_port_down(routed):
    """Ядро в сбое — порты не работают: правила по on_port_down, пока ядро снова не запустится."""
    c, g, _ = routed
    c.rules.set_on_port_down(DIRECT)
    c.rules.save(Rule("claude", ["claude.exe"], action=GROUP, group_id=g.id))
    c.ports._loaded[g.id] = LOADED
    c.routing.sync()
    assert verdicts(c) == [g.id]
    c.ports._on_core("state", {"state": State.FAILED, "detail": "не найден xray.exe"})
    assert verdicts(c) == [DIRECT]
    c.ports._on_core("state", {"state": State.RUNNING, "detail": ""})
    assert verdicts(c) == [g.id]


def test_hub_port_moved(routed):
    """Ядро сменило порт хаба (прежний занят) — роутер получает новый."""
    c, g, applied = routed
    c.ports._loaded[g.id] = LOADED
    c.rules.save(Rule("claude", ["claude.exe"], action=GROUP, group_id=g.id))
    assert applied[-1]["hub_port"] == c.ports.hub_port
    c.ports.core.hub_port += 1
    c.ports._on_core("hub", {"port": c.ports.core.hub_port})
    assert applied[-1]["hub_port"] == c.ports.hub_port and verdicts(c) == [g.id]


def test_group_rev(routed_core):
    """Сменился сервер группы — у роутера другой rev: он закроет её соединения. xray новый сервер не принял — группа
    на прежнем, rev тот же."""
    c, g, applied, core, _ = routed_core
    c.store.catalog.set_servers(MANUAL, servers("trojan://p@h.com:443#a", "trojan://p@h.com:444#b",
                                                "trojan://p@h.com:445#c"))
    refs = [Catalog.ref(s) for s in c.store.catalog.servers_in(MANUAL)]
    g.pinned = refs

    def rev(ref) -> int:
        g.working = ref.server_id
        c.sync()
        return applied[-1]["groups"][g.id]["rev"]

    first = rev(refs[0])
    c.rules.save(Rule("claude", ["claude.exe"], action=GROUP, group_id=g.id))
    assert rev(refs[0]) == first and (second := rev(refs[1])) != first
    held = core.live[g.id]
    core.on_apply = lambda frags: core.live.update({g.id: held})
    assert rev(refs[2]) == second


def test_routing_off(routed, monkeypatch):
    c, _, applied = routed
    c.set_routing(False)
    assert applied[-1] is None
    monkeypatch.setattr(exes, "router_missing", lambda path: "Не найден роутер")
    c.set_routing(True)
    assert applied[-1] is None and c.tun.status == Status(State.FAILED, "Не найден роутер")


def test_conflicts(routed, monkeypatch):
    """Другие перехватчики — при запуске роутера: короткое предупреждение и Tun.conflicts для рамки «Правил»."""
    c, _, _ = routed
    monkeypatch.setattr(tun.processes, "running", lambda: [("Proxifier.exe", ""), ("happ.exe", ""), ("a.exe", "")])
    c.routing.sync()
    assert c.tun.conflicts == ["Happ", "Proxifier"]
    events = drain(c)
    assert any(kind == "error" and "Happ, Proxifier" in args[0] for kind, *args in events)
    c.set_routing(False)
    assert c.tun.conflicts == []


def test_updated_after_uac_denied(routed):
    """Отказ UAC выключил маршрутизацию; повторный запуск из консоли обновления включает её и сообщает состояние TUN."""
    c = routed[0]
    c.tun._on_declined()
    assert c.store.settings.routing_enabled is False
    sent = []
    c.updated(SimpleNamespace(send=lambda running, error: sent.append((running, error))))
    assert c.store.settings.routing_enabled is True
    for state in (State.STARTING, State.FAILED, State.RUNNING):
        c.tun._set_status(Status(state, "причина"))
    assert sent == [(False, ""), (False, "причина"), (True, "")]
