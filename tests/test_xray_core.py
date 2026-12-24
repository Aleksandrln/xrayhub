"""XrayCore.apply: дифф серверов портов и пользователей хаба → вызовы API (xray не нужен)."""
import pytest

from common import loopback
from engine.status import State
from engine.xray import config as xray_config, core
from engine.xray.core import XrayCore


class _Api:
    """reject(name, arg) — xray отклоняет вызов; alive — API отвечает."""

    def __init__(self):
        self.calls = []
        self.alive = True
        self.reject = lambda name, arg: False

    def ready(self):
        return self.alive

    def __getattr__(self, name):
        def call(*args):
            arg = args[0] if len(args) == 1 else args
            self.calls.append((name, arg))
            if self.reject(name, arg):
                raise core.ApiError(f"{name}: rejected")
        return call


def _frag(port, gen, balancer=False):
    ob = f"px-{port}-{gen}"
    return xray_config.Fragment(port, [{"tag": ob, "protocol": "freedom"}], [{"ruleTag": f"r-{port}-{gen}-0",
                                                                              "outboundTag": ob}],
                                [{"tag": f"bl-{port}-{gen}", "selector": [ob]}] if balancer else [])


_USERS = {"port-1": 1, "port-2": 2}


@pytest.fixture
def running():
    """Ядро в состоянии RUNNING с портами 1 и 2 и их пользователями хаба."""
    c = XrayCore("xray", lambda kind, data: events.append((kind, data)), "secret")
    events = []
    c._live = {1: _frag(1, 1), 2: _frag(2, 2, balancer=True)}
    c.fragments, c.users, c._live_users = dict(c._live), dict(_USERS), dict(_USERS)
    c._events.state = State.RUNNING
    c._xray.api = _Api()
    return c, c._xray.api, events


def _names(api):
    """Пустые вызовы API сам пропускает: remove_users(тег, []) тоже."""
    return [name for name, arg in api.calls if (arg[-1] if isinstance(arg, tuple) else arg)]


def test_same_fragments_no_calls(running):
    c, api, events = running
    c.apply(dict(c._live), dict(_USERS))
    assert _names(api) == [] and events == []


def test_switch_server(running):
    c, api, events = running
    new = _frag(1, 3)
    c.apply({1: new, 2: c._live[2]}, dict(_USERS))
    assert _names(api) == ["add_outbounds", "set_routing", "remove_outbounds"]
    calls = dict(api.calls)
    assert [o["tag"] for o in calls["add_outbounds"]] == ["px-1-3"]
    assert calls["remove_outbounds"] == ["px-1-1"]
    routing = calls["set_routing"]["routing"]
    assert [(r["ruleTag"], r["inboundTag"], r["user"]) for r in routing["rules"]] == [
        ("refuse", ["hub"], ["refuse"]), ("r-1-3-0", ["hub"], ["port-1"]), ("r-2-2-0", ["hub"], ["port-2"])]
    assert [b["tag"] for b in routing["balancers"]] == ["bl-2-2"]
    assert c.active == {1, 2} and events == [("server", {"group": 1, "ok": True, "error": ""})]


def test_users_added_before_rules_removed_after(running):
    """Пользователь слота правила приложений: добавляется до замены правил, удаляется после."""
    c, api, _ = running
    c.apply(dict(c._live), _USERS | {"slot-1": 2})
    assert _names(api) == ["add_users", "set_routing"]
    ib = dict(api.calls)["add_users"]
    assert ib["tag"] == "hub" and ib["port"] == c.hub_port and [u["email"] for u in ib["settings"]["clients"]] == [
        "slot-1"]
    assert dict(api.calls)["set_routing"]["routing"]["rules"][2]["user"] == ["port-2", "slot-1"]
    api.calls.clear()
    c.apply(dict(c._live), dict(_USERS))
    assert [(n, a) for n, a in api.calls if a][-1] == ("remove_users", ("hub", ["slot-1"]))


def test_remove_port_drops_balancer(running):
    c, api, _ = running
    c.apply({1: c._live[1]}, {"port-1": 1})
    calls = dict(api.calls)
    assert _names(api) == ["set_routing", "remove_users", "remove_outbounds"]
    assert calls["remove_outbounds"] == ["px-2-2"]
    assert calls["set_routing"]["routing"]["balancers"] == []
    assert c.active == {1}


def test_api_error_restarts(running, monkeypatch):
    """API не отвечает — перезапуск; отказ xray при работающем API перезапуска не вызывает."""
    c, api, _ = running
    restarts = []
    monkeypatch.setattr(c, "_restart", restarts.append)
    api.reject = lambda name, arg: name == "set_routing"
    api.alive = False
    c.apply({1: c._live[1]}, {"port-1": 1})
    assert restarts == ["перенастройка"]


@pytest.mark.parametrize("error, detail", [
    (FileNotFoundError(2, "нет файла"), "не найден xray.exe — укажите путь в настройках"),
    (PermissionError(13, "нет прав"), "не удалось запустить xray: [Errno 13] нет прав"),
])
def test_not_started_no_retry(monkeypatch, error, detail):
    """Процесс не запустился — FAILED без повторов: ждёт перезапуска ядра."""
    events = []
    c = XrayCore("xray", lambda kind, data: events.append((kind, data)), "secret")
    monkeypatch.setattr(c._xray, "start", lambda *a: (_ for _ in ()).throw(error))
    c._want_running = True
    c._launch()
    assert events[-1] == ("state", {"state": State.FAILED, "detail": detail})
    assert not c._backoff.due and not any(k == "log" for k, _ in events)


def _bad(name, arg):
    """xray не принимает правила порта 3."""
    return name == "set_routing" and any(r["ruleTag"].startswith("r-3-") for r in arg["routing"]["rules"])


def test_rejected_port_rolled_back(running):
    """Отказ xray — шаг откатывается, порты применяются по одному: отклонённый остаётся как был, прочие — новые."""
    c, api, events = running
    api.reject = _bad
    new2, bad = _frag(2, 5), _frag(3, 4)
    users = _USERS | {"port-3": 3}
    c.apply({1: c._live[1], 2: new2, 3: bad}, users)
    calls = [(n, a) for n, a in api.calls if a]
    assert ("remove_outbounds", ["px-3-4"]) in calls and ("remove_users", ("hub", ["port-3"])) in calls  # откат
    assert c._live == {1: c._live[1], 2: new2}
    assert ("server", {"group": 2, "ok": True, "error": ""}) in events
    assert events[-1][1]["group"] == 3 and not events[-1][1]["ok"]
    api.calls.clear()
    c.apply(dict(c.fragments), users)                            # тот же отклонённый фрагмент не пробуется
    assert _names(api) == []


def test_rejected_change_keeps_old_server(running):
    c, api, events = running
    api.reject = _bad
    old = c._live[1]
    bad = _frag(1, 3)
    bad.routing_rules[0]["ruleTag"] = "r-3-x"
    c.apply({1: bad, 2: c._live[2]}, dict(_USERS))
    assert c._live[1] is old and "прежний сервер" in events[-1][1]["error"]
    api.reject = lambda name, arg: False
    c.apply({1: _frag(1, 4), 2: c._live[2]}, dict(_USERS))      # новый фрагмент порта — снова пробуется
    assert [o["tag"] for o in c._live[1].outbounds] == ["px-1-4"]


def test_not_running_only_stores(running):
    c, api, _ = running
    c._events.state = State.STOPPED
    c.apply({5: _frag(5, 1)}, {"port-5": 5})
    assert api.calls == [] and list(c.fragments) == [5]


def test_output_without_own_time(running):
    """Время строки — в файле лога; у xray оно второе."""
    c, _, events = running
    c._on_output("2026/10/30 00:43:15.571800 [Info] [301] app/dispatcher: sniffed domain: a.com")
    c._on_output("Xray 26.1.1 started")
    assert [d["line"] for k, d in events if k == "log"] == [
        "[xray] [Info] [301] app/dispatcher: sniffed domain: a.com", "[xray] Xray 26.1.1 started"]
    assert c.version == "Xray 26.1.1"   # для строки состояния, без `xray version`


def test_rates_by_hub_users(running):
    """Статистика порта — счётчики его пользователей хаба: передний процесс и слоты правил приложений."""
    c, _, _ = running
    c._live_users = _USERS | {"slot-0": 1, "slot-1": 1}
    c._rates({"user>>>port-1>>>traffic>>>uplink": 10, "user>>>slot-0>>>traffic>>>uplink": 10})
    rates = c._rates({"user>>>port-1>>>traffic>>>uplink": 20, "user>>>slot-0>>>traffic>>>uplink": 14,
                      "user>>>slot-1>>>traffic>>>uplink": 6, "inbound>>>hub>>>traffic>>>uplink": 100})
    assert set(rates) == {1, 2} and rates[1].up_bytes == 14 and rates[1].up > 0 and rates[2].up_bytes == 0


def test_busy_hub_port_moves(running, monkeypatch):
    """Порт хаба занят при запуске — новый порт, событие hub."""
    c, _, events = running
    old = c.hub_port
    monkeypatch.setattr(core.loopback, "port_free", lambda port: port != old)
    monkeypatch.setattr(c._xray, "start", lambda config, api_port: started.append(config))
    monkeypatch.setattr(c._xray, "wait_api", lambda timeout: False)
    started = []
    c._launch()
    assert c.hub_port != old and ("hub", {"port": c.hub_port}) in events
    assert started[0]["inbounds"][0]["port"] == c.hub_port and started[0]["inbounds"][0]["protocol"] == "vless"


def test_hub_has_refuse_user(monkeypatch):
    """Вход хаба при запуске — с пользователем отказа, правило ведёт его в outbound refuse."""
    c = XrayCore("xray", lambda kind, data: None, "secret")
    started = []

    def start(config, api_port):
        started.append(config)
        raise OSError("stop")

    monkeypatch.setattr(c._xray, "start", start)
    c._launch()
    hub = next(ib for ib in started[0]["inbounds"] if ib["tag"] == xray_config.HUB_TAG)
    assert hub["settings"]["clients"] == [{"id": loopback.user_id("secret", "refuse"), "email": "refuse"}]
    assert started[0]["routing"]["rules"] == [{"ruleTag": "refuse", "inboundTag": ["hub"], "user": ["refuse"],
                                               "outboundTag": "refuse"}]
    refuse = next(o for o in started[0]["outbounds"] if o["tag"] == "refuse")
    assert refuse["settings"]["finalRules"] == [{"action": "block"}] and refuse["settings"]["redirect"]
