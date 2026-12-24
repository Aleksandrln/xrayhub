"""Шаблоны assets/xray.toml и подстановка ${имя}."""
from dataclasses import replace

import pytest

from common import loopback
from common.parser.models import Server
from engine.xray import config as xray_config


def test_render_keeps_type_and_formats_strings():
    t = {"port": "${port}", "listen": "127.0.0.1:${port}", "list": ["${x}"], "n": 3}
    assert xray_config._render(t, port=10808, x="a") == {"port": 10808, "listen": "127.0.0.1:10808", "list": ["a"],
                                                         "n": 3}


def test_render_unknown_variable():
    with pytest.raises(KeyError):
        xray_config._render({"a": "${nope}"})


def test_render_does_not_share_template():
    c = xray_config._base_config(1)
    c["outbounds"].append({"tag": "x"})
    assert len(xray_config._base_config(1)["outbounds"]) == 3


def test_base_config_substitution():
    c = xray_config._base_config(1234, "debug", "http://probe/204")
    assert c["api"]["listen"] == "127.0.0.1:1234"
    assert c["log"]["loglevel"] == "debug"
    assert c["burstObservatory"]["subjectSelector"] == [xray_config._OBS_PREFIX]
    assert c["burstObservatory"]["pingConfig"]["destination"] == "http://probe/204"


def test_front_config():
    spec = xray_config.FrontSpec("0.0.0.0", 20001, "uuid-1")
    c = xray_config.front_config(10808, spec, "error")
    ib, ob = c["inbounds"][0], c["outbounds"][0]
    assert (ib["listen"], ib["port"], ib["protocol"], ib["settings"]) == ("0.0.0.0", 10808, "mixed",
                                                                          {"auth": "noauth", "udp": True})
    assert ob["protocol"] == "vless" and ob["settings"]["vnext"] == [
        {"address": "127.0.0.1", "port": 20001, "users": [{"id": "uuid-1", "encryption": "none"}]}]
    assert c["log"] == {"loglevel": "error", "access": "none"}
    c = xray_config.front_config(10808, replace(spec, auth=("u", "p")))
    assert c["inbounds"][0]["settings"] == {"auth": "password", "udp": True,
                                            "accounts": [{"user": "u", "pass": "p"}]}
    c = xray_config.front_config(10808, spec)   # шаблон не изменился
    assert c["inbounds"][0]["settings"]["auth"] == "noauth"


def test_batch_config_binds_rules_to_own_inbound():
    frags = {p: xray_config.fragment(Server("a", "vless", "h", 1, raw="a", outbound={"protocol": "vless"}), str(p), 0)
             for p in (30001, 30002)}
    c = xray_config.batch_config(frags)
    assert [i["port"] for i in c["inbounds"]] == [30001, 30002]
    assert [r["inboundTag"] for r in c["routing"]["rules"]] == [["in-30001"], ["in-30002"]]
    assert "api" not in c


def test_template_requires_block_first(tmp_path):
    p = tmp_path / "xray.toml"
    p.write_text('[[base.outbounds]]\ntag = "direct"\nprotocol = "freedom"\n', "utf-8")
    with pytest.raises(ValueError):
        xray_config._load_templates(p)


def test_template_requires_empty_routing(tmp_path):
    p = tmp_path / "xray.toml"
    p.write_text('[[base.outbounds]]\ntag = "block"\nprotocol = "blackhole"\n'
                 '[base.routing]\nrules = [{ outboundTag = "direct" }]\n', "utf-8")
    with pytest.raises(ValueError):
        xray_config._load_templates(p)


def test_hub_and_routing():
    """Правила порта — для входа hub и всех пользователей порта (передний процесс и слоты); у порта без пользователей
    правил нет (маршрут по умолчанию block). Правила чужих inbound JSON-конфига отбрасываются."""
    ib = xray_config.hub_inbound(20001, ["port-10808", "slot-1"], "pw")
    assert (ib["tag"], ib["listen"], ib["port"], ib["protocol"]) == ("hub", "127.0.0.1", 20001, "vless")
    assert ib["settings"]["clients"][1] == {"id": loopback.user_id("pw", "slot-1"), "email": "slot-1"}
    cfg = {"inbounds": [{"tag": "socks-in", "protocol": "socks"}, {"tag": "dns-in", "protocol": "dokodemo-door"}],
           "outbounds": [{"tag": "a", "protocol": "vless"}, {"tag": "b", "protocol": "freedom"}],
           "routing": {"rules": [{"inboundTag": ["socks-in"], "domain": ["x.com"], "outboundTag": "b"},
                                 {"inboundTag": ["dns-in"], "outboundTag": "b"}]}}
    port = xray_config.fragment(Server("j", "vless", "h", 1, raw="j", config=cfg), 10808, 3)
    other = xray_config.fragment(Server("k", "vless", "h", 1, raw="k", outbound={"protocol": "vless"}), 10900, 4)
    assert [r.get("domain") for r in port.routing_rules] == [["x.com"], None]
    rules = xray_config.routing([port, other], {"port-10808": 10808, "slot-1": 10808, "slot-2": 10901})["rules"]
    assert [(r["ruleTag"], r["inboundTag"], r["user"]) for r in rules] == [   # отказ — всегда первым
        ("refuse", ["hub"], ["refuse"]),
        ("r-10808-3-0", ["hub"], ["port-10808", "slot-1"]), ("r-10808-3-1", ["hub"], ["port-10808", "slot-1"])]
    assert rules[1]["domain"] == ["x.com"] and rules[2]["outboundTag"] == "px-10808-3-a"
    hub = xray_config.hub_config(1, 20001, "pw")
    assert hub["routing"]["rules"] == [rules[0]] and hub["inbounds"][-1]["settings"]["clients"] == [
        {"id": loopback.user_id("pw", "refuse"), "email": "refuse"}]
    assert xray_config._base_config(1)["policy"]["levels"]["0"] == {"statsUserUplink": True, "statsUserDownlink": True}


def test_transition():
    """Добавить — новые outbounds и пользователи, удалить — ушедшие; правила — только если изменились."""
    def frag(port, gen):
        ob = f"px-{port}-{gen}"
        return xray_config.Fragment(port, [{"tag": ob}], [{"ruleTag": f"r-{port}-{gen}", "outboundTag": ob}])

    a, b, b2 = frag(1, 1), frag(2, 1), frag(2, 2)
    users = {"port-1": 1, "port-2": 2}
    t = xray_config.transition({1: a, 2: b}, users, {1: a, 2: b2}, {"port-1": 1, "port-2": 2, "slot-1": 1})
    assert (t.add_outbounds, t.add_users, t.remove_users, t.remove_outbounds) == (
        [{"tag": "px-2-2"}], ["slot-1"], [], ["px-2-1"])
    assert [r["ruleTag"] for r in t.routing["rules"]] == ["refuse", "r-1-1", "r-2-2"]
    same = xray_config.transition({1: a}, {"port-1": 1, "slot-1": 1}, {1: a}, {"port-1": 1})
    assert (same.routing, same.add_outbounds, same.remove_users, same.remove_outbounds) == (
        {"rules": [{"ruleTag": "refuse", "inboundTag": ["hub"], "user": ["refuse"], "outboundTag": "refuse"},
                   {"ruleTag": "r-1-1", "outboundTag": "px-1-1", "inboundTag": ["hub"], "user": ["port-1"]}],
         "balancers": []}, [], ["slot-1"], [])
    assert xray_config.transition({1: a}, users, {1: a}, users).routing is None


def test_port_rules():
    """Правила без приложений — первыми и только для передних процессов портов (не слотов); цель-группа — её
    правила с условиями правила, правило группы с тем же полем пропускается; группы нет в ядре — правила нет."""
    cfg = {"outbounds": [{"tag": "a", "protocol": "vless"}, {"tag": "b", "protocol": "freedom"}],
           "routing": {"rules": [{"domain": ["geosite:ru"], "outboundTag": "b"},
                                 {"network": "udp", "outboundTag": "b"}]}}
    json_port = xray_config.fragment(Server("j", "vless", "h", 1, raw="j", config=cfg), 10808, 3)
    simple = xray_config.fragment(Server("k", "vless", "h", 1, raw="k", outbound={"protocol": "vless"}), 10900, 4)
    users = {"port-10808": 10808, "port-10900": 10900, "slot-1": 10900}
    prs = [xray_config.PortRule({"domain": ["domain:x.com"]}, 10808),
           xray_config.PortRule({"ip": ["10.0.0.0/8"]}, "block"), xray_config.PortRule({"port": "443"}, 10999)]
    rules = xray_config.routing([json_port, simple], users, prs)["rules"]
    head = [r for r in rules if r["ruleTag"].startswith("h-")]
    assert rules[1:1 + len(head)] == head and all(r["user"] == ["port-10808", "port-10900"] for r in head)
    assert [(r["ruleTag"], r.get("network"), r.get("outboundTag")) for r in head] == [
        ("h-0-1", "udp", "px-10808-3-b"), ("h-0-2", None, "px-10808-3-a"), ("h-1", None, "block")]
    assert head[0]["domain"] == ["domain:x.com"] and head[2]["ip"] == ["10.0.0.0/8"]
    only_slots = xray_config.routing([simple], {"slot-1": 10900}, prs)["rules"]
    assert not [r for r in only_slots if r["ruleTag"].startswith("h-")]
    t = xray_config.transition({10900: simple}, users, {10900: simple}, users, [], prs[1:2])
    assert t.routing is not None and t.routing["rules"][1]["ruleTag"] == "h-0"
