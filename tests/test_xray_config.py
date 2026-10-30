"""Шаблоны assets/xray.toml и подстановка ${имя}."""
import pytest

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
    c = xray_config.base_config(1)
    c["outbounds"].append({"tag": "x"})
    assert len(xray_config.base_config(1)["outbounds"]) == 2


def test_base_config_substitution():
    c = xray_config.base_config(1234, "debug", "http://probe/204")
    assert c["api"]["listen"] == "127.0.0.1:1234"
    assert c["log"]["loglevel"] == "debug"
    assert c["burstObservatory"]["subjectSelector"] == [xray_config._OBS_PREFIX]
    assert c["burstObservatory"]["pingConfig"]["destination"] == "http://probe/204"


def test_inbound_auth_and_sniffing():
    ib = xray_config._inbound(10808, "0.0.0.0", auth=("u", "p"), sniffing={"enabled": False})
    assert ib["port"] == 10808 and ib["tag"] == "in-10808"
    assert ib["settings"] == {"auth": "password", "udp": True, "accounts": [{"user": "u", "pass": "p"}]}
    assert ib["sniffing"] == {"enabled": False}
    assert xray_config._inbound(10808, "127.0.0.1")["settings"] == {"auth": "noauth", "udp": True}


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


def test_hub_fragment():
    """Пользователь хаба — по правилам порта группы (копии для входа hub); без порта или порт не поднят — правил нет
    (маршрут по умолчанию block)."""
    hub = xray_config.hub_fragment(20001, "pw", ["slot-0", "slot-1", "slot-2", "slot-others"],
                                   {"slot-1": 10808, "slot-others": 10808, "slot-2": 10900})
    assert hub.inbound["tag"] == "hub" and hub.inbound["listen"] == "127.0.0.1" and hub.inbound["port"] == 20001
    assert hub.inbound["settings"]["accounts"][0] == {"user": "slot-0", "pass": "pw"}
    assert hub.outbounds == [] and hub.users == {"slot-1": 10808, "slot-others": 10808, "slot-2": 10900}
    cfg = {"outbounds": [{"tag": "a", "protocol": "vless"}, {"tag": "b", "protocol": "freedom"}],
           "routing": {"rules": [{"domain": ["x.com"], "outboundTag": "b"}]}}
    port = xray_config.fragment(Server("j", "vless", "h", 1, raw="j", config=cfg), 10808, 3)
    rules = xray_config.routing([port, hub])["rules"]
    assert rules[:2] == port.rules
    hub_users = {"inboundTag": ["hub"], "user": ["slot-1", "slot-others"]}
    assert rules[2:] == [r | hub_users | {"ruleTag": "hub-" + r["ruleTag"]} for r in port.rules]
    assert rules[2]["domain"] == ["x.com"]
    assert xray_config.base_config(1)["policy"]["levels"]["0"] == {"statsUserUplink": True, "statsUserDownlink": True}
