"""app/actions/probe.py: внешний IP, самый быстрый сервер, проверка всех."""
import pytest

from app.actions import probe as probe_actions
from app.state.models import Group
from common.events import Event
from common.texts import T
from fakes import drain


def test_exit_ip(ctrl, monkeypatch):
    monkeypatch.setattr(ctrl.pings, "submit", lambda fn, *args: fn(*args))
    answers = ["fl=1\nip=1.2.3.4\nloc=DE\n", "<html>"]
    ctrl.store.settings.ip_url = "https://ip.test/"
    urls = []
    monkeypatch.setattr(probe_actions, "fetch",
                        lambda url, parse, timeout, port: urls.append(url) or parse(answers.pop(0), None))
    drain(ctrl)
    for _ in range(2):
        ctrl.probe.exit_ip(Group("g", port=1))
    (found, text), (failed, _) = drain(ctrl)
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


def test_choose_fastest(two_subs):
    c, sub, a, x, y, z = two_subs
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
    events = drain(c)
    assert ("info", f"Рабочий: {z.name} · 80 мс") in events and events[-1] == ("error", "Нет доступных серверов")


def test_ping_all_once(ctrl, monkeypatch):
    calls = []
    monkeypatch.setattr(ctrl.pings, "check", lambda servers, *args: calls.append(args[2]))
    assert ctrl.probe.ping_all([]) and not ctrl.probe.ping_all([])   # прежний ещё идёт
    calls[0](True)
    assert ctrl.probe.ping_all([]) and len(calls) == 2
