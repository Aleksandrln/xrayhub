"""Правила в работающем sing-box: условия, слоты с промежутками, порядок шагов перехода, хаб xray."""
import json
import re

import pytest

from common.runtime.singbox import ClashError
from engine import tunrules
from engine.tunrules import ALL, BLOCK, DIRECT, KEEP, OTHERS, TARGET, Route, TunRules

_MATCH_ALL, assign, conditions = tunrules._MATCH_ALL, tunrules._assign, tunrules._conditions


class _Api:
    def __init__(self, log: list):
        self.log, self.conns = log, []

    def select(self, selector: str, outbound: str) -> None:
        self.log.append(("select", selector.rsplit("-", 1)[1], outbound.split("-")[0]))

    def connections(self) -> dict:
        return {"connections": self.conns}

    def disconnect(self, conn_id: str = "") -> None:
        self.log.append(("close", conn_id))


@pytest.fixture
def rules(tmp_path):
    """TunRules и журнал шагов: запись файла (тег, условия) и выбор selector (слот, xr/direct)."""
    r, log = TunRules(tmp_path / "rules"), []
    write = r._files.write

    def logged(tag, rs):
        if r._files._written.get(tag) != rs:
            log.append(("write", tag, len(rs)))
        write(tag, rs)

    r._files.write = logged
    return r, log, _Api(log), tmp_path / "rules"


def _others(target=DIRECT):
    return Route(target, id="others")


def test_conditions_and_or():
    """В одном правиле sing-box domain_suffix и ip_cidr — OR; правило пользователя требует AND."""
    (r,) = conditions(Route(DIRECT, ["a.exe"], ["example.com"], ["1.2.3.0/24"], [443]))
    assert r["type"] == "logical" and r["mode"] == "and"
    main, extra = r["rules"]
    assert main["domain_suffix"] == ["example.com"] and main["port"] == [443] and "ip_cidr" not in main
    assert extra == {"ip_cidr": ["1.2.3.0/24"]}
    assert "type" not in conditions(Route(DIRECT, ip_cidr=["1.2.3.4"]))[0]
    assert conditions(Route(BLOCK)) == [_MATCH_ALL]


@pytest.mark.parametrize("proc, path, match", [
    ("claude.exe", r"C:\Users\u\AppData\Local\AnthropicClaude\app-1.2\claude.exe", True),
    ("claude.exe", r"C:\Apps\Claude.EXE", True),
    ("claude.exe", r"C:\Apps\myclaude.exe", False),
    ("xray", "/usr/local/bin/xray", True),
    (r"C:\Program Files\App (x86)\a+b.exe", r"c:\program files\app (x86)\a+b.exe", True),
    (r"C:\Program Files\App (x86)\a+b.exe", r"D:\Program Files\App (x86)\a+b.exe", False),
])
def test_process_regex(proc, path, match):
    # синтаксис Python re здесь совпадает с RE2 (Go): экранирование пунктуации, (?i), классы
    assert bool(re.search(tunrules._process_regex(proc), path)) == match


def test_port_items():
    assert tunrules.port_items([443, "80", "8000-9000", "1000:2000", ":1024", "60000:"]) == (
        [443, 80], ["8000:9000", "1000:2000", ":1024", "60000:"])
    for bad in ("0", "70000", "9000-8000", "x", "-", "1-2-3"):
        with pytest.raises(ValueError):
            tunrules.port_items([bad])


def test_check_cidr():
    tunrules.check_cidr(["1.2.3.4", "10.0.0.0/8", "fd00::/8", "10.0.0.1/8"])
    with pytest.raises(ValueError):
        tunrules.check_cidr(["example.com"])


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
    assert p1.layout.slots == 16 and p1.layout.hub_port
    r.new_layout()
    p3 = r.plan([Route(DIRECT, ["a.exe"], id="a")], _others())
    assert p3.layout.gen != p1.layout.gen and p3.layout.hub_port == p1.layout.hub_port
    r.new_layout(hub_port=True)
    assert r.plan([], _others()).layout.gen != p3.layout.gen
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
    assert len(files) == 2 * 16 + 1
    assert files["slot-1"] and not files["slot-1-block"] and files["slot-3-block"] and not files["slot-3"]
    assert files["slot-others-block"] == [_MATCH_ALL]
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


def test_hub_and_rule_of(rules):
    r, *_ = rules
    plan = r.plan([Route(10808, ["a.exe"], id="a"), Route(DIRECT, ["b.exe"], id="b")], _others(10900))
    assert plan.users == {"slot-1": 10808, "slot-others": 10900}
    hub = r.hub(plan)
    assert hub.port == plan.layout.hub_port and hub.users == plan.users
    assert len(hub.inbound["settings"]["accounts"]) == 17 and hub.inbound["listen"] == "127.0.0.1"
    gen = plan.layout.gen
    assert r.rule_of([f"xr-{gen}-1", f"sel-{gen}-1"]) == "a"
    assert r.rule_of([DIRECT, f"sel-{gen}-others"]) == "others"
    assert r.rule_of([DIRECT, "sel-old-1"]) == "" and r.rule_of([DIRECT]) == ""


@pytest.mark.parametrize("rule, meta, match", [
    ({"process_path_regex": [tunrules._process_regex("a.exe")]}, {"processPath": "/opt/a.exe (root)"}, True),
    ({"process_path_regex": [tunrules._process_regex("a.exe")]}, {"processPath": r"C:\\x\\ba.exe"}, False),
    ({"domain_suffix": ["a.com"]}, {"host": "WWW.A.com"}, True),
    ({"domain_suffix": ["a.com"]}, {"host": "a.com"}, True),
    ({"domain_suffix": ["a.com"]}, {"host": "ba.com"}, False),
    ({"domain_suffix": [".a.com"]}, {"host": "a.com"}, False),
    ({"domain_suffix": ["a.com"]}, {"host": "", "destinationIP": "1.2.3.4"}, False),
    ({"ip_cidr": ["10.0.0.0/8"]}, {"destinationIP": "10.1.2.3"}, True),
    ({"ip_cidr": ["10.0.0.0/8"]}, {"destinationIP": "::1"}, False),
    ({"port": [443], "port_range": [":80"]}, {"destinationPort": "443"}, False),  # поля — AND
    ({"port_range": ["8000:9000", "60000:"]}, {"destinationPort": "60001"}, True),
    (_MATCH_ALL, {"network": "udp"}, True),
    ({"type": "logical", "mode": "and", "rules": [{"domain_suffix": ["a.com"]}, {"ip_cidr": ["1.2.3.0/24"]}]},
     {"host": "a.com", "destinationIP": "1.2.3.4"}, True),
])
def test_matches(rule, meta, match):
    assert tunrules._matches(rule, meta) == match


def _conn(cid, chain, gen, slot, **meta):
    return {"id": cid, "chains": [chain, f"sel-{gen}-{slot}"] if slot is not None else [chain], "metadata": meta}


@pytest.mark.parametrize("mode, change, closed", [
    (KEEP, {"a": DIRECT}, []),                              # смена цели — соединения остаются
    (KEEP, {"a": BLOCK}, ["c1"]),                           # блокировка закрывает всегда
    (TARGET, {"a": DIRECT}, ["c1"]),
    (TARGET, {"a": 10808, "procs": ["a.exe", "c.exe"]}, []),  # условия — не цель
    (ALL, {"a": 10808, "procs": ["a.exe", "c.exe"]}, ["c3"]),  # c.exe теперь в правиле a: через прокси
    (ALL, {"a": 10808, "procs": ["c.exe"]}, ["c1", "c3"]),     # a.exe ушёл в «Все остальные»: напрямую
    (ALL, {"a": 10808, "others": BLOCK}, ["c3"]),
])
def test_reconnect(rules, monkeypatch, mode, change, closed):
    """Закрываются открытые соединения, которым по новому плану положена другая цель; соединения ядер — никогда."""
    monkeypatch.setattr(tunrules, "_RELOAD_WAIT", 0)
    r, log, api, _ = rules
    plan = r.plan([Route(10808, ["a.exe"], id="a"), Route(DIRECT, domains=["b.com"], id="b")], _others())
    r.restart(plan)
    r.select(api)
    g = plan.layout.gen
    api.conns = [_conn("c1", f"xr-{g}-1", g, 1, processPath="/x/a.exe", host="a.com", network="tcp"),
                 _conn("c2", DIRECT, g, 3, processPath="/x/b.exe", host="b.com", network="tcp"),
                 _conn("c3", DIRECT, g, OTHERS, processPath="/x/c.exe", host="c.com", network="tcp"),
                 _conn("c4", DIRECT, g, None, processPath="/x/xray", network="tcp")]
    log.clear()
    routes = [Route(change["a"], change.get("procs", ["a.exe"]), id="a"), Route(DIRECT, domains=["b.com"], id="b")]
    r.apply(r.plan(routes, _others(change.get("others", DIRECT))), api, mode)
    assert [x[1] for x in log if x[0] == "close"] == closed
