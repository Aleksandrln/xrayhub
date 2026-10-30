"""Шаблоны assets/xray.toml и подстановка ${имя}."""
import pytest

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
    """Пользователь хаба — в порт группы через loopback; без порта — правила нет (маршрут по умолчанию block)."""
    f = xray_config.hub_fragment(20001, "pw", ["slot-0", "slot-1", "slot-others"],
                                 {"slot-1": 10808, "slot-others": 10808})
    assert f.inbound["tag"] == "hub" and f.inbound["listen"] == "127.0.0.1" and f.inbound["port"] == 20001
    assert f.inbound["settings"]["accounts"][0] == {"user": "slot-0", "pass": "pw"}
    assert f.outbounds == [{"tag": "lo-10808", "protocol": "loopback", "settings": {"inboundTag": "in-10808"}}]
    assert [(r["user"], r["outboundTag"]) for r in f.rules] == [(["slot-1"], "lo-10808"), (["slot-others"], "lo-10808")]
    assert f.users == {"slot-1": 10808, "slot-others": 10808}
    assert xray_config.base_config(1)["policy"]["levels"]["0"] == {"statsUserUplink": True, "statsUserDownlink": True}
