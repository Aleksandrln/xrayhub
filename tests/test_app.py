"""Controller без ядра: добавление подписок из вставленного текста, набор портов для ядра."""
from email.message import Message
from types import SimpleNamespace

from app.controller import Controller, _parse_subscription
from app.models import Binding, Subscription
from app.store import MANUAL, Store
from engine.core import State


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
    monkeypatch.setattr(c, "xray_ok", lambda: (True, ""))
    applied = []
    c.core, c.core_state = SimpleNamespace(apply=applied.append), State.RUNNING
    c.store.bindings = [Binding(1080, MANUAL, a.id, a.name, True), Binding(1081, MANUAL, a.id, a.name, True)]
    c._sync()
    c.store.bindings[1].server_id = b.id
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
    assert _parse_subscription(stub, h)[2] == ""
    h["X-Hwid-Not-Supported"] = "true"                      # регистр заголовков не важен
    servers, errors, refusal = _parse_subscription(stub, h)
    assert refusal == "x-hwid-not-supported" and len(servers) == 1 and not errors
    h["x-hwid-max-devices-reached"] = "true"
    assert _parse_subscription(stub, h)[2] == "x-hwid-max-devices-reached"
