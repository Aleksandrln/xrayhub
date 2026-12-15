"""План маршрутизации и его применение в работающем sing-box: слоты с промежутками, порядок шагов перехода,
пользователи хаба xray, закрытие открытых соединений, проверка условий по соединению."""
import json

import pytest

from engine.routing import live, plan as routing
from engine.routing.live import LiveRules
from engine.routing.plan import BLOCK, DIRECT, Planner, Route
from engine.singbox import match, rules as singbox_rules
from engine.singbox.layout import OTHERS
from engine.singbox.program import ClashError
from engine.singbox.rules import MATCH_ALL

assign = routing._assign


class _Api:
    def __init__(self, log: list):
        self.log, self.conns = log, []

    def select(self, selector: str, outbound: str) -> None:
        self.log.append(("select", selector.rsplit("-", 1)[1], outbound.split("-")[0]))

    def connections(self) -> dict:
        return {"connections": self.conns}

    def disconnect(self, conn_id: str = "") -> None:
        self.log.append(("close", conn_id))
        self.conns = [c for c in self.conns if c.get("id") != conn_id]


class _Rules:
    """Planner и LiveRules вместе, как в Tun."""

    def __init__(self, folder):
        self.planner, self.live = Planner(), LiveRules(folder)
        self.new_layout = self.planner.new_layout
        self.restart, self.apply, self.select = self.live.restart, self.live.apply, self.live.select

    def plan(self, routes, default, hub_port=20000):
        return self.planner.plan(routes, default, hub_port, "secret")


@pytest.fixture
def rules(tmp_path, monkeypatch):
    """Planner, LiveRules и журнал шагов: запись файла (тег, условия) и выбор selector (слот, xr/direct)."""
    monkeypatch.setattr(live, "_REFUSED_AT", 0)
    monkeypatch.setattr(live, "_RELOAD", 0)
    r, log = _Rules(tmp_path / "rules"), []
    files = r.live._files
    write = files.write

    def logged(tag, rs):
        if files._written.get(tag) != rs:
            log.append(("write", tag, len(rs)))
        return write(tag, rs)

    files.write = logged
    return r, log, _Api(log), tmp_path / "rules"


def _others(target=DIRECT):
    return Route(target, id="others")


def test_assign_keeps_slots():
    """Вставка, удаление и перенос не сдвигают остальные правила."""
    old = {"a": 1, "b": 3}
    assert assign(["a", "b", "c"], old, 16) == {"a": 1, "b": 3, "c": 5}   # в конец — через промежуток
    assert assign(["a", "c", "b"], old, 16) == {"a": 1, "c": 2, "b": 3}   # между
    assert assign(["c", "a", "b"], old, 16) == {"c": 0, "a": 1, "b": 3}   # в начало
    assert assign(["a"], {"a": 1, "x": 3}, 16) == {"a": 1}                  # удаление
    assert assign(["b", "a"], old, 16) == {"b": 3, "a": 5}                  # перенос: на месте наибольшая часть
    assert assign(["a", "c", "b"], {"a": 1, "b": 2}, 16) is None            # промежутка нет
    assert assign(["a", "b"], {"a": 14}, 16) == {"a": 14, "b": 15}
    assert assign(["a", "b", "c"], {"a": 14}, 16) is None


def test_plan_layout(rules):
    r, *_ = rules
    p1 = r.plan([Route(DIRECT, ["a.exe"], id="a")], _others())
    p2 = r.plan([Route(DIRECT, ["a.exe"], id="a"), Route(BLOCK, ["b.exe"], id="b")], _others())
    assert p2.layout == p1.layout and set(p2.entries) == {1, 3, OTHERS}
    assert p1.layout.slots == 16 and p1.layout.upstream_port
    r.new_layout()
    p3 = r.plan([Route(DIRECT, ["a.exe"], id="a")], _others())
    assert p3.layout.gen != p1.layout.gen and p3.layout.upstream_port == p1.layout.upstream_port
    p4 = r.plan([], _others(), hub_port=20001)    # другой порт хаба — новая раскладка
    assert p4.layout.gen != p3.layout.gen and p4.layout.upstream_port == 20001
    many = [Route(DIRECT, [f"{i}.exe"], id=str(i)) for i in range(20)]
    assert r.plan(many, _others()).layout.slots == 64


def test_restart_writes_all_files(rules):
    r, log, api, folder = rules
    (folder / "old").mkdir(parents=True)
    (folder / "old" / "slot-0.json").write_text("{}")
    plan = r.plan([Route(10808, ["a.exe"], id="a"), Route(BLOCK, ["b.exe"], id="b")], _others(BLOCK))
    r.restart(plan)
    assert [f.name for f in folder.iterdir()] == [plan.layout.gen]  # набор прежней раскладки удалён
    files = {f.stem: json.loads(f.read_text())["rules"] for f in (folder / plan.layout.gen).iterdir()}
    assert len(files) == 2 * 16 + 3
    assert files["known"] == [{"process_path_regex": [".*"]}]  # отказ неизвестным выключен
    assert files["revive-udp"] == []                          # UDP блокировок — reject
    assert files["slot-1"] and not files["slot-1-block"] and files["slot-3-block"] and not files["slot-3"]
    assert files["slot-others-block"] == [MATCH_ALL]
    r.select(api)
    assert [x for x in log if x[0] == "select"] == [("select", s, "xr") for s in ("1", "3", "others")]


def test_transitions_never_bypass(rules):
    """Промежуточное состояние — прежний или новый план, мимо прокси трафик не уходит."""
    r, log, api, _ = rules
    a = lambda target, *procs: Route(target, list(procs) or ["a.exe"], id="a")  # noqa: E731
    r.restart(r.plan([a(10808)], _others()))
    r.select(api)

    def step(*routes, others=DIRECT):
        log.clear()
        r.apply(r.plan(list(routes), _others(others)), api)
        return list(log)

    assert step(a(DIRECT)) == [("select", "1", "direct")]                     # условия те же — только выбор
    assert step(a(10808)) == [("select", "1", "xr")]
    assert step(a(DIRECT, "a.exe", "b.exe")) == [("write", "slot-1", 1), ("select", "1", "direct")]
    assert step(a(BLOCK)) == [("select", "1", "xr"),                                  # хаб без порта: блок
                              ("write", "slot-1-block", 1), ("write", "slot-1", 0)]
    assert step(a(10808)) == [("write", "slot-1", 1), ("write", "slot-1-block", 0)]
    b = Route(DIRECT, ["b.exe"], id="b")
    assert step(b, a(10808)) == [("select", "0", "direct"), ("write", "slot-0", 1)]  # вставка перед
    assert step(a(10808)) == [("write", "slot-0", 0)]                                 # удаление
    assert step(a(10808), b) == [("select", "3", "direct"), ("write", "slot-3", 1)]
    assert step(b, a(10808)) == [("select", "5", "xr"), ("write", "slot-5", 1),      # перенос: сначала новое
                                 ("write", "slot-1", 0)]                              # место, потом старое
    assert step(b, a(10808), others=BLOCK) == [("select", "others", "xr"), ("write", "slot-others-block", 1)]


def test_apply_without_api_selects_on_start(rules):
    r, log, api, _ = rules
    r.restart(r.plan([Route(DIRECT, ["a.exe"], id="a")], _others()))
    r.apply(r.plan([Route(10808, ["a.exe"], id="a")], _others()), None)
    assert not [x for x in log if x[0] == "select"]
    r.select(api)
    assert ("select", "1", "xr") in log and ("select", "others", "direct") in log


def test_failed_select_retried(rules):
    """Сбой Clash API не теряет выбор: следующий apply выставляет его снова."""
    r, log, api, _ = rules
    r.restart(r.plan([Route(DIRECT, ["a.exe"], id="a")], _others()))
    r.select(api)

    class Failing:
        def select(self, selector, outbound):
            raise ClashError("PUT: HTTP 500")

    plan = r.plan([Route(10808, ["a.exe"], id="a")], _others())
    with pytest.raises(ClashError):
        r.apply(plan, Failing())
    log.clear()
    r.apply(plan, api)
    assert log == [("select", "1", "xr")]


def _rule_of(plan, chains):
    return e.rule_id if (e := plan.entry_of(chains)) else ""


def test_app_users_and_rule_of(rules):
    r, *_ = rules
    plan = r.plan([Route(10808, ["a.exe"], id="a"), Route(DIRECT, ["b.exe"], id="b"),
                   Route(BLOCK, ["c.exe"], id="c")], _others(10900))
    assert plan.app_rules == {"slot-1": 10808, "slot-others": 10900}  # у блокирующего пользователя в хабе нет
    gen = plan.layout.gen
    assert _rule_of(plan, [f"xr-{gen}-1", f"sel-{gen}-1"]) == "a"
    assert _rule_of(plan, [DIRECT, f"sel-{gen}-others"]) == "others"
    assert _rule_of(plan, [DIRECT, "sel-old-1"]) == "" and _rule_of(plan, [DIRECT]) == ""


def _conn(cid, chain, gen, slot, **meta):
    return {"id": cid, "chains": [chain, f"sel-{gen}-{slot}"] if slot is not None else [chain], "metadata": meta}


_A = dict(processPath="/x/a.exe", host="a.com", network="tcp", destinationPort="443")
_Z = dict(processPath="/x/z.exe", host="z.com", network="tcp", destinationPort="443")
_C = dict(processPath="/x/c.exe", host="c.com", network="tcp", destinationPort="443")


@pytest.mark.parametrize("case, routes, others, switched, closed", [
    ("ничего не изменилось", None, DIRECT, set(), []),
    ("перенос правила в другую группу", [Route(10900, ["a.exe", "z.exe"], id="a")], DIRECT, set(), ["ca", "cz"]),
    ("правило → «Напрямую»", [Route(DIRECT, ["a.exe", "z.exe"], id="a")], DIRECT, set(), ["ca", "cz"]),
    ("правило → «Блокировать»", [Route(BLOCK, ["a.exe", "z.exe"], id="a")], DIRECT, set(), ["ca", "cz"]),
    ("правило удалено → «Все остальные»", [], DIRECT, set(), ["ca", "cz"]),
    ("правило удалено, «Все остальные» туда же", [], 10808, set(), ["cc"]),
    ("перенос одного exe в правило другой группы",
     [Route(10900, ["a.exe"], id="n"), Route(10808, ["z.exe"], id="a")], DIRECT, set(), ["ca"]),
    ("перенос одного exe в правило той же цели",
     [Route(10808, ["a.exe"], id="n"), Route(10808, ["z.exe"], id="a")], DIRECT, set(), []),
    ("новое правило для приложения из «Все остальные»",
     [Route(10808, ["a.exe", "z.exe"], id="a"), Route(10900, ["c.exe"], id="c")], DIRECT, set(), ["cc"]),
    ("сменился сервер группы правила", None, DIRECT, {10808}, ["ca", "cz"]),
    ("сменился сервер другой группы", None, DIRECT, {10900}, []),
    ("смена цели «Все остальные»", None, 10900, set(), ["cc"]),
])
def test_reconnect(rules, case, routes, others, switched, closed):
    """Закрываются открытые соединения, чей путь по новому плану другой: другая цель первого подходящего правила
    или порт, где ядро сменило сервер. Соединения ядер (не слоты) — никогда."""
    r, log, api, _ = rules
    start = [Route(10808, ["a.exe", "z.exe"], id="a")]
    plan = r.plan(start, _others())
    r.restart(plan)
    r.select(api)
    g = plan.layout.gen
    api.conns = [_conn("ca", f"xr-{g}-1", g, 1, **_A), _conn("cz", f"xr-{g}-1", g, 1, **_Z),
                 _conn("cc", DIRECT, g, OTHERS, **_C), _conn("cx", DIRECT, g, None, processPath="/x/xray")]
    log.clear()
    r.apply(r.plan(start if routes is None else routes, _others(others)), api, switched)
    assert sorted(x[1] for x in log if x[0] == "close") == closed, case


def test_reconnect_after_rule_gone(rules):
    """Правило удалено, его соединение осталось на той же цели («Все остальные» туда же): при следующей смене
    цели оно проверяется по цели ушедшего правила."""
    r, log, api, _ = rules
    plan = r.plan([Route(10808, ["c.exe"], id="c")], _others(10808))
    r.restart(plan)
    g = plan.layout.gen
    api.conns = [_conn("cc", f"xr-{g}-1", g, 1, **_C)]
    r.apply(r.plan([], _others(10808)), api)
    assert not [x for x in log if x[0] == "close"]
    r.apply(r.plan([], _others(BLOCK)), api)
    assert [x[1] for x in log if x[0] == "close"] == ["cc"]


def test_reconnect_unknown_process(rules):
    """Путь процесса не найден: условие не проверить — правило то же, если оно не изменилось, иначе закрыть."""
    r, log, api, _ = rules
    plan = r.plan([Route(10808, ["a.exe"], id="a"), Route(DIRECT, domains=["b.com"], id="b")], _others())
    r.restart(plan)
    g = plan.layout.gen
    api.conns = [_conn("c1", f"xr-{g}-1", g, 1, host="a.com", network="tcp"),
                 _conn("c3", DIRECT, g, 3, host="b.com", network="tcp")]
    r.apply(r.plan([Route(10808, ["a.exe"], id="a"), Route(10900, domains=["b.com"], id="b")], _others()), api)
    assert [x[1] for x in log if x[0] == "close"] == ["c3"]
    log.clear()
    api.conns = api.conns[:1]
    r.apply(r.plan([Route(10900, ["a.exe"], id="a"), Route(10900, domains=["b.com"], id="b")], _others()), api)
    assert [x[1] for x in log if x[0] == "close"] == ["c1"]


def _refused(cid, **meta):
    return {"id": cid, "chains": ["refuse"], "metadata": {"network": "udp", **meta}}


def test_reconnect_refused_udp(rules):
    """Сеанс отказа UDP закрывается, если по новому плану соединение не блокируется."""
    r, log, api, _ = rules
    plan = r.plan([Route(BLOCK, ["a.exe"], id="a")], _others(BLOCK))
    r.restart(plan)
    api.conns = [_refused("ra", processPath="/x/a.exe"), _refused("rc", processPath="/x/c.exe")]
    r.apply(r.plan([Route(10808, ["a.exe"], id="a")], _others(BLOCK)), api)   # с a.exe блокировка снята
    assert [x[1] for x in log if x[0] == "close"] == ["ra"]
    log.clear()
    api.conns.append(_refused("ra", processPath="/x/a.exe"))
    r.apply(r.plan([Route(10808, ["a.exe"], id="a")], _others(DIRECT)), api)  # «Все остальные» — напрямую
    assert sorted(x[1] for x in log if x[0] == "close") == ["ra", "rc"]


def test_refused_closed_twice(rules, monkeypatch):
    """sing-box перечитал файл позже первого закрытия — пакет снова в отказе, новый сеанс закрывается на _RELOAD."""
    r, log, api, _ = rules
    r.restart(r.plan([Route(BLOCK, ["a.exe"], id="a")], _others()))
    api.conns = [_refused("r1", processPath="/x/a.exe")]
    late = iter([[_refused("r2", processPath="/x/a.exe")]])
    monkeypatch.setattr(live.time, "sleep", lambda _s: api.conns or api.conns.extend(next(late, [])))
    r.apply(r.plan([Route(DIRECT, ["a.exe"], id="a")], _others()), api)
    assert [x[1] for x in log if x[0] == "close"] == ["r1", "r2"]
    log.clear()
    api.conns = [_refused("r3", processPath="/x/a.exe")]
    late = iter([[_refused("r4", processPath="/x/a.exe")]])
    r.live.known([], api)
    r.live.known(["a.exe"], api)
    assert [x[1] for x in log if x[0] == "close"] == ["r3", "r4"]


def test_known_closes_refused(rules):
    """Программа стала известной — её сеансы отказа UDP закрываются; None — известна любая."""
    r, log, api, _ = rules
    r.restart(r.plan([], _others()))

    def conns() -> list[dict]:
        return [_refused("ra", processPath="C:\\x\\A.exe"), _refused("rb", processPath="/x/b.exe (root)"),
                _refused("rs", processPath=":System"), _conn("cc", DIRECT, "g", OTHERS, **_C)]

    api.conns = conns()
    r.live.known([], api)                                     # отказ включён: снимать нечего
    r.live.known(["a.exe", "system"], api)
    assert [x[1] for x in log if x[0] == "close"] == ["ra", "rs"]
    assert r.live._files._written["known"] == [singbox_rules.names_rule(["a.exe", "system"])]
    log.clear()
    api.conns = conns()
    r.live.known(["system"], api)                             # новых известных нет
    assert not [x for x in log if x[0] == "close"]
    r.live.known(None, api)
    assert r.live._files._written["known"] == [{"process_path_regex": [".*"]}]
    assert [x[1] for x in log if x[0] == "close"] == ["ra", "rb", "rs"]


def test_revive_file(rules):
    """revive: UDP блокировок — в REFUSE (файл подходит под любое соединение) или reject (пусто); и после restart."""
    r, log, *_ = rules
    r.live.revive(True)
    plan = r.plan([], _others())
    r.restart(plan)
    assert ("write", "revive-udp", 1) in log
    log.clear()
    r.live.revive(False)
    assert log == [("write", "revive-udp", 0)]


@pytest.mark.parametrize("conds, meta, verdict", [
    (dict(processes=["Telegram.exe"]), dict(processPath="C:\\T\\telegram.exe"), True),
    (dict(processes=["Telegram.exe"]), dict(processPath="C:\\T\\xtelegram.exe"), False),
    (dict(processes=["Telegram.exe"]), dict(), None),
    (dict(processes=["kpa"]), dict(processPath="/opt/bin/kpa (root)"), True),           # Linux: «(пользователь)»
    (dict(processes=["C:\\T\\Telegram.exe"]), dict(processPath="c:\\t\\telegram.exe"), True),
    (dict(domains=["example.com"]), dict(host="www.Example.com"), True),
    (dict(domains=["example.com"]), dict(host="badexample.com"), False),
    (dict(domains=[".example.com"]), dict(host="example.com"), False),
    (dict(domains=["example.com"]), dict(destinationIP="1.2.3.4"), False),
    (dict(ip_cidr=["10.0.0.0/8"]), dict(destinationIP="10.1.2.3"), True),
    (dict(domains=["a.com"], ip_cidr=["10.0.0.0/8"]), dict(host="a.com", destinationIP="198.18.0.5"), False),
    (dict(ports=[443, "8000-9000"]), dict(destinationPort="8080"), True),
    (dict(ports=[":1024"]), dict(destinationPort="2000"), False),
    (dict(processes=["a.exe"], ports=[443]), dict(destinationPort="80"), False),   # AND: известное «нет» решает
    (dict(), dict(network="udp"), True),
])
def test_matches(conds, meta, verdict):
    args = {"processes": [], "domains": [], "ip_cidr": [], "ports": []} | conds
    assert match.matches(singbox_rules.conditions(**args), meta) is verdict


def test_port_rule():
    """Правило для портов в xray: только без приложений и с условием; суффиксы и диапазоны — как в sing-box."""
    assert routing.port_rule(Route(DIRECT, ["a.exe"], domains=["x.com"])) is None
    assert routing.port_rule(Route(DIRECT)) is None
    pr = routing.port_rule(Route(10808, domains=["Example.com", ".sub.org"], ip_cidr=["1.2.3.4"],
                                 ports=[443, "8000-9000", ":1024", "60000:"]))
    assert pr.target == 10808 and pr.match == {
        "domain": ["domain:example.com", "regexp:\\.sub\\.org$"], "ip": ["1.2.3.4"],
        "port": "443,8000-9000,1-1024,60000-65535"}
