"""Подписки и ручные серверы: заголовки запроса, отказ панели, добавление по ссылке."""
import platform
import sys
import threading
from email.message import Message
from functools import partial

from app.controller import Controller
from app.services.loader import _parse_answer
from app.state.catalog import MANUAL, Catalog
from app.state.models import Subscription, device_hwid
from app.state.store import Store
from common import certpin
from common.parser.models import Server
from fakes import loaded, servers
from helpers import run_threads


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


def test_add_manual_server(inline_pool, ctrl, tmp_path, monkeypatch):
    """Сервер по ссылке: дописывается в MANUAL, повтор ссылки пропускается, allowInsecure заменяется пином."""
    monkeypatch.setattr(certpin, "untrusted_sha256", lambda *key: "aa")
    monkeypatch.setattr(ctrl, "sync", lambda: None)
    links = ["vless://u@h.com:443?security=tls&allowInsecure=1#a", "vless://u@h.com:444#b"]
    for link in (*links, links[0]):
        ctrl.subs.add_servers(servers(link))
    s = loaded(tmp_path)
    a, b = s.catalog.servers_in(MANUAL)
    assert ([a.name, b.name], s.catalog.subscriptions) == (["a", "b"], [])
    assert a.outbound["streamSettings"]["tlsSettings"] == {"pinnedPeerCertSha256": "aa"}
    ctrl.subs.remove_manual_server(a.id)
    assert [x.name for x in ctrl.store.catalog.servers_in(MANUAL)] == ["b"]


def test_add_manual_concurrent():
    """Добавления из нескольких потоков не теряют серверы друг друга."""
    cat = Catalog()
    added = servers(*(f"trojan://p@h.com:{i}#s{i}" for i in range(1, 401)))
    start = threading.Barrier(4)

    def work(part: list[Server]) -> None:
        start.wait()
        for s in part:
            cat.add_manual([s])
    interval = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    try:
        run_threads(*(partial(work, added[i::4]) for i in range(4)))
    finally:
        sys.setswitchinterval(interval)
    assert {s.id for s in cat.servers_in(MANUAL)} == {s.id for s in added}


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
