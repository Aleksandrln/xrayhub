"""Шаблоны assets/xray.toml и подстановка ${имя}."""
from dataclasses import replace

import pytest

from common import loopback
from common.parser.models import Server
from engine.singbox import config as singbox_config
from engine.xray import config as xray_config


def test_render_unknown_variable():
    with pytest.raises(KeyError):
        xray_config._render({"a": "${nope}"})


def test_base_config_substitution():
    c = xray_config._base_config(1234, "debug", "http://probe/204")
    assert c["api"]["listen"] == "127.0.0.1:1234"
    assert c["log"]["loglevel"] == "debug"
    assert c["burstObservatory"]["subjectSelector"] == [xray_config._OBS_PREFIX]
    assert c["burstObservatory"]["pingConfig"]["destination"] == "http://probe/204"


def test_base_knows_router_fakeip():
    """Диапазоны FakeIP — как у роутера: иначе адрес из порта группы ушёл бы на сервер вместо домена."""
    pools = [p["ipPool"] for p in xray_config._base_config(1)["fakedns"]]
    assert pools == [r.value for r in singbox_config._FakeIP]


def test_front_config():
    spec = xray_config.FrontSpec("0.0.0.0", 20001, "uuid-1")
    c = xray_config.front_config(10808, spec, "error")
    ib, ob = c["inbounds"][0], c["outbounds"][0]
    assert (ib["listen"], ib["port"], ib["protocol"], ib["settings"]) == ("0.0.0.0", 10808, "mixed",
                                                                          {"auth": "noauth", "udp": True})
    assert ob["protocol"] == "vless" and ob["settings"] == {"address": "127.0.0.1", "port": 20001, "id": "uuid-1",
                                                           "encryption": "none"}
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
    assert [(i["port"], i["protocol"]) for i in c["inbounds"]] == [(30001, "mixed"), (30002, "mixed")]
    assert c["outbounds"][0]["tag"] == "block"                  # маршрут по умолчанию — block, а не первый сервер
    assert [r["inboundTag"] for r in c["routing"]["rules"]] == [["in-30001"], ["in-30002"]]
    assert "api" not in c


def test_template_requires_block_first(tmp_path):
    p = tmp_path / "xray.toml"
    p.write_text('[[base.outbounds]]\ntag = "direct"\nprotocol = "freedom"\n', "utf-8")
    with pytest.raises(ValueError):
        xray_config._load_templates(p)


def test_template_requires_empty_routing(tmp_path):
    p = tmp_path / "xray.toml"
    p.write_text('[[base.outbounds]]\ntag = "block"\nprotocol = "freedom"\n'
                 'settings.firewall = [{ action = "block", delay = 0, logLevel = "none" }]\n'
                 '[base.routing]\nrules = [{ outboundTag = "direct" }]\n', "utf-8")
    with pytest.raises(ValueError):
        xray_config._load_templates(p)


def test_hub_and_routing():
    """Правила порта — для входа hub и всех пользователей порта (передний процесс и роутер); у порта без пользователей
    правил нет (маршрут по умолчанию block). Правила чужих inbound JSON-конфига отбрасываются."""
    ib = xray_config.hub_inbound(20001, ["port-10808", "app-1"], "pw")
    assert (ib["tag"], ib["listen"], ib["port"], ib["protocol"]) == ("hub", "127.0.0.1", 20001, "vless")
    assert ib["settings"]["clients"][1] == {"id": loopback.user_id("pw", "app-1"), "email": "app-1"}
    cfg = {"inbounds": [{"tag": "socks-in", "protocol": "socks"}, {"tag": "dns-in", "protocol": "dokodemo-door"}],
           "outbounds": [{"tag": "a", "protocol": "vless"}, {"tag": "b", "protocol": "freedom"}],
           "routing": {"rules": [{"inboundTag": ["socks-in"], "domain": ["x.com"], "outboundTag": "b"},
                                 {"inboundTag": ["dns-in"], "outboundTag": "b"}]}}
    port = xray_config.fragment(Server("j", "vless", "h", 1, raw="j", config=cfg), 10808, 3)
    other = xray_config.fragment(Server("k", "vless", "h", 1, raw="k", outbound={"protocol": "vless"}), 10900, 4)
    assert [r.get("domain") for r in port.routing_rules] == [["x.com"], None]
    rules = xray_config.routing([port, other], {"port-10808": 10808, "app-1": 10808, "app-9": 10901})["rules"]
    assert [(r["ruleTag"], r["inboundTag"], r["user"]) for r in rules] == [
        ("r-10808-3-0", ["hub"], ["app-1", "port-10808"]), ("r-10808-3-1", ["hub"], ["app-1", "port-10808"])]
    assert rules[0]["domain"] == ["x.com"] and rules[1]["outboundTag"] == "px-10808-3-a"
    hub = xray_config.hub_config(1, 20001, "pw")
    assert hub["routing"]["rules"] == [] and hub["inbounds"][-1]["settings"]["clients"] == []
    assert xray_config._base_config(1)["policy"]["levels"]["0"] == {"statsUserUplink": True, "statsUserDownlink": True}


def test_port_rules():
    """Правила без приложений — первыми и только для передних процессов портов (не роутера); цель-группа — её
    правила с условиями правила, правило группы с тем же полем пропускается; группы нет в ядре — правила нет."""
    cfg = {"outbounds": [{"tag": "a", "protocol": "vless"}, {"tag": "b", "protocol": "freedom"}],
           "routing": {"rules": [{"domain": ["geosite:ru"], "outboundTag": "b"},
                                 {"network": "udp", "outboundTag": "b"}]}}
    json_port = xray_config.fragment(Server("j", "vless", "h", 1, raw="j", config=cfg), 10808, 3)
    simple = xray_config.fragment(Server("k", "vless", "h", 1, raw="k", outbound={"protocol": "vless"}), 10900, 4)
    users = {"port-10808": 10808, "port-10900": 10900, "app-1": 10900}
    prs = [xray_config.PortRule({"domain": ["domain:x.com"]}, 10808),
           xray_config.PortRule({"ip": ["10.0.0.0/8"]}, "block"), xray_config.PortRule({"port": "443"}, 10999)]
    rules = xray_config.routing([json_port, simple], users, prs)["rules"]
    head = [r for r in rules if r["ruleTag"].startswith("h-")]
    assert rules[:len(head)] == head and all(r["user"] == ["port-10808", "port-10900"] for r in head)
    assert [(r["ruleTag"], r.get("network"), r.get("outboundTag")) for r in head] == [
        ("h-0-1", "udp", "px-10808-3-b"), ("h-0-2", None, "px-10808-3-a"), ("h-1", None, "block")]
    assert head[0]["domain"] == ["domain:x.com"] and head[2]["ip"] == ["10.0.0.0/8"]
    only_apps = xray_config.routing([simple], {"app-1": 10900}, prs)["rules"]
    assert not [r for r in only_apps if r["ruleTag"].startswith("h-")]
    t = xray_config.transition({10900: simple}, users, {10900: simple}, users, [], prs[1:2])
    assert t.routing is not None and t.routing["rules"][0]["ruleTag"] == "h-0"
