"""Конфиг sing-box: порядок правил, слоты (rule-set и selector), DNS, IPv6."""
from common import loopback
from engine.singbox import config as singbox_config
from engine.singbox.config import IPv6
from engine.singbox.layout import DIRECT, Layout

_LAY = Layout(2, "g1", 20001, "hubpw")


def _cfg(**kw):
    return singbox_config.config(_LAY, ["xray.exe", "sing-box.exe"], 9090, "s3cr3t", **kw)


def _blocked(tag):
    """Блокировка: UDP при непустом revive-udp — в refuse (сеанс закроется при снятии), остальное — reject."""
    return [{"type": "logical", "mode": "and", "action": "route", "outbound": "refuse",
             "rules": [{"rule_set": tag}, {"network": ["udp"]}, {"rule_set": "revive-udp"}]},
            {"rule_set": tag, "action": "reject"}]


def test_fixed_rule_order_and_slots():
    c = _cfg()
    rules = c["route"]["rules"]
    assert rules[0] == {"action": "sniff"}
    assert rules[1] == {"protocol": "dns", "action": "hijack-dns"}
    assert rules[2]["outbound"] == DIRECT and len(rules[2]["process_path_regex"]) == 2
    assert rules[3:] == [
        *_blocked("slot-0-block"), {"rule_set": "slot-0", "action": "route", "outbound": "sel-g1-0"},
        *_blocked("slot-1-block"), {"rule_set": "slot-1", "action": "route", "outbound": "sel-g1-1"},
        {"type": "logical", "mode": "and", "action": "route", "outbound": "refuse",   # неизвестная программа:
         "rules": [{"process_path_regex": [".+"]}, {"rule_set": "known", "invert": True}, {"network": ["udp"]}]},
        {"type": "logical", "mode": "and", "action": "reject",   # отказ, не «Все остальные»
         "rules": [{"process_path_regex": [".+"]}, {"rule_set": "known", "invert": True}]},
        *_blocked("slot-others-block")]
    assert c["route"]["final"] == "sel-g1-others" and c["route"]["find_process"]
    assert [r["path"] for r in c["route"]["rule_set"]] == [
        "rules/g1/slot-0-block.json", "rules/g1/slot-0.json", "rules/g1/slot-1-block.json", "rules/g1/slot-1.json",
        "rules/g1/slot-others-block.json", "rules/g1/known.json", "rules/g1/revive-udp.json"]
    assert c["experimental"]["clash_api"] == {"external_controller": "127.0.0.1:9090", "secret": "s3cr3t"}
    assert c["inbounds"][0]["auto_route"] and c["inbounds"][0]["strict_route"]
    assert len(c["inbounds"][0]["address"]) == 2
    assert "route_exclude_address" not in c["inbounds"][0]


def test_slot_outbounds():
    """xr — VLESS в хаб с пользователем слота; selector начинает с xr (пользователя без порта хаб отклоняет)."""
    obs = {o["tag"]: o for o in _cfg()["outbounds"]}
    assert list(obs) == ["xr-g1-0", "sel-g1-0", "xr-g1-1", "sel-g1-1", "xr-g1-others", "sel-g1-others", DIRECT,
                         "refuse"]
    assert obs["xr-g1-1"] == {"type": "vless", "tag": "xr-g1-1", "server": "127.0.0.1", "server_port": 20001,
                              "uuid": loopback.user_id("hubpw", "slot-1"), "packet_encoding": "xudp"}
    assert obs["refuse"] == {"type": "vless", "tag": "refuse", "server": "127.0.0.1", "server_port": 20001,
                             "uuid": loopback.user_id("hubpw", loopback.REFUSE_USER), "packet_encoding": "xudp"}
    assert obs["sel-g1-others"] == {"type": "selector", "tag": "sel-g1-others",
                                    "outbounds": ["xr-g1-others", DIRECT], "default": "xr-g1-others",
                                    "interrupt_exist_connections": False}


def test_ipv6_modes():
    """Без маршрута IPv6 адрес IPv6 остаётся (иначе strict_route закрывает ::1), но IPv6 в TUN не идёт."""
    local = _cfg(ipv6=IPv6.LOCAL)
    assert len(local["inbounds"][0]["address"]) == 2 and local["inbounds"][0]["strict_route"]
    assert local["inbounds"][0]["route_exclude_address"] == ["::/0"]
    assert local["dns"]["strategy"] == "ipv4_only" and "inet6_range" not in local["dns"]["servers"][1]
    assert {"query_type": ["AAAA"], "action": "predefined", "rcode": "NOERROR"} in local["dns"]["rules"]
    off = _cfg(ipv6=IPv6.OFF)["inbounds"][0]
    assert off["address"] == ["172.19.0.1/30"] and off["strict_route"] and "route_exclude_address" not in off


def test_dns_fakeip():
    """A/AAAA — FakeIP (домен резолвится по маршруту приложения), локальные имена — настоящие, остальное — local."""
    c = _cfg()
    dns = c["dns"]
    assert [x["tag"] for x in dns["servers"]] == ["local", "fakeip"] and dns["final"] == "local"
    assert dns["rules"][0]["server"] == "local" and "msftncsi.com" in dns["rules"][0]["domain_suffix"]
    assert dns["rules"][-1] == {"query_type": ["A", "AAAA"], "server": "fakeip"}
    assert c["route"]["default_domain_resolver"] == "local"
    assert c["experimental"]["cache_file"] == {"enabled": True, "path": "cache.db", "store_fakeip": True}


def test_loglevel():
    assert _cfg()["log"] == {"level": "warn"}
    assert _cfg(loglevel="none")["log"] == {"disabled": True}
