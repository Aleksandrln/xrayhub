"""Загрузка подписок: расписание, трафик и срок из заголовков, неудачная загрузка, сравнение серверов порта."""
import itertools
import json
import time
from dataclasses import replace
from email.message import Message

import pytest

from app.services import loader, ports
from app.state.models import Group, SubInfo, Subscription
from app.state.store import Store
from common.events import Event
from common.parser.parse import parse_text

X, Y = "trojan://p@x.com:443#x", "trojan://p@x.com:444#y"
USERINFO = "upload=1; download=2; total=100; expire=2000000000"


def _headers(**fields: str) -> Message:
    m = Message()
    for k, v in fields.items():
        m[k.replace("_", "-")] = v
    return m


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Loader без пула и сети: answer["body"], answer["headers"] — ответ панели; body — исключение: нет связи."""
    store, events, answer = Store(tmp_path), [], {"body": X, "headers": _headers()}

    def fake(call, url, parse, headers, **kw):
        if isinstance(answer["body"], Exception):
            raise answer["body"]
        return parse(answer["body"], answer["headers"])

    monkeypatch.setattr(loader, "any_way", fake)
    ld = loader.Loader(store, lambda *e: events.append(e), lambda: None, lambda: None)
    monkeypatch.setattr(ld._pool, "submit", lambda fn, *args: fn(*args))
    sub = Subscription("s", "https://a.example.ru/1")
    store.catalog.subscriptions.append(sub)
    return ld, store, sub, answer, events


@pytest.mark.parametrize("value,info", [
    (USERINFO, SubInfo(3, 100, 2000000000)),
    ("upload=0;download=5.5;total=0;expire=0", SubInfo(5)),
    ("upload=; total=abc; expire=nan; download", SubInfo()),
    ("total=10; expire=4102444800000", SubInfo(0, 10)),   # миллисекунды
    ("", SubInfo()),
])
def test_parse_info(value, info):
    assert loader._parse_info(_headers(Subscription_Userinfo=value)) == info
    timed = loader._parse_info(_headers(Subscription_Userinfo=value, Profile_Update_Interval="6"))
    assert timed == replace(info, interval=6)


def test_info_saved(env, tmp_path):
    ld, store, sub, answer, _ = env
    answer["headers"] = _headers(subscription_userinfo=USERINFO)
    ld.refresh(sub)
    s = Store(tmp_path)
    s.load()
    assert s.catalog.subscriptions[0].info == SubInfo(3, 100, 2000000000)
    d = json.loads(s.path.read_text("utf-8"))["subscriptions"][0]
    assert Subscription.from_dict(d | {"info": None}).info == SubInfo()


def test_failed_keeps_servers(env):
    """Нет связи, отказ панели и пустой список серверы не меняют; трафик и срок пустого ответа видны."""
    ld, store, sub, answer, events = env
    ld.refresh(sub)
    updated = sub.updated
    for body, headers in ((OSError("no"), {}), ("", {"subscription_userinfo": USERINFO}),
                          (Y, {"x_hwid_not_supported": "true"})):
        answer.update(body=body, headers=_headers(**headers))
        events.clear()
        ld.refresh(sub)
        assert [s.name for s in store.catalog.servers_in(sub.id)] == ["x"] and sub.updated == updated
        assert ld.errors[sub.id] and [e[0] for e in events] == [Event.BUSY, Event.ERROR, Event.BUSY]
    assert sub.info.total == 100
    answer.update(body=Y, headers=_headers())
    ld.refresh(sub)
    assert sub.id not in ld.errors and sub.info == SubInfo()


def test_auto_is_silent(env):
    """По расписанию — без тостов; пропавший рабочий сервер остаётся, в логе — строка."""
    ld, store, sub, answer, events = env
    ld.refresh(sub, auto=True)
    x = store.catalog.servers_in(sub.id)[0]
    store.groups.append(Group("g", free=store.catalog.ref(x), working=x.id))
    answer["body"] = Y
    ld.refresh(sub, auto=True)
    answer["body"] = OSError("no")
    ld.refresh(sub, auto=True)
    assert not {Event.ERROR, Event.INFO} & {e[0] for e in events}
    assert sum("x" in e[1] and "[s]" in e[1] for e in events if e[0] == Event.LOG) == 1
    assert store.catalog.resolve(store.groups[0]) is x and x.gone


def test_due(env, monkeypatch):
    ld, _, sub, answer, _ = env
    now = [1_800_000_000.0]
    monkeypatch.setattr(time, "time", lambda: now[0])

    def after(sec: float) -> bool:
        return (now.__setitem__(0, start + sec), ld.due(sub))[1]

    assert ld.due(sub)                                       # не загружалась
    ld.refresh(sub)
    start = now[0]
    assert not after(12 * 3600 - 1) and after(12 * 3600)
    sub.info.interval = 6
    assert not after(6 * 3600 - 1) and after(6 * 3600)
    sub.info.interval = 0.01                                 # не чаще раза в час
    assert not after(3599) and after(3600)
    answer["body"] = OSError("no")
    ld.refresh(sub, auto=True)
    start = now[0]
    assert not after(1799) and after(1800)                   # повтор после неудачи
    assert after(-86400)                                     # часы перевели назад


def test_port_key():
    """Порт переключается, только когда меняется то, что уходит в ядро: не имя, но пин сертификата."""
    gen = itertools.count(1)

    def plan(srv, prev):
        srv.id = "s1"
        return ports._plan({1080: srv}, prev, gen)[0]

    first = plan(parse_text("vless://u@h.com:443?security=tls#DE 10GB")[0][0], {})
    renamed = plan(parse_text("vless://u@h.com:443?security=tls#DE 9GB")[0][0], first)
    assert renamed[1080] is first[1080]
    srv = parse_text("vless://u@h.com:443?security=tls#DE 9GB")[0][0]
    srv.outbound["streamSettings"]["tlsSettings"]["pinnedPeerCertSha256"] = "aa"
    assert plan(srv, renamed)[1080] is not first[1080]
    cfg = {"remarks": "a", "meta": {"serverDescription": "1"}, "outbounds": [
        {"protocol": "trojan", "tag": "p", "settings": {"servers": [{"address": "h", "port": 1, "password": "p"}]}}]}
    a = plan(parse_text(json.dumps([cfg]))[0][0], {})
    assert plan(parse_text(json.dumps([cfg | {"remarks": "b", "meta": {}}]))[0][0], a)[1080] is a[1080]
