"""Конфиг sing-box: порядок правил, условия AND/OR, порты, действия."""
import re

import pytest

from engine import singconf
from engine.singconf import BLOCK, DIRECT, Route


def _cfg(routes, default=DIRECT):
    return singconf.config(routes, default, ["xray.exe", "sing-box.exe"], 9090, "s3cr3t")


def test_fixed_rule_order_and_outbounds():
    c = _cfg([Route(10808, ["claude.exe"]), Route(BLOCK, ["a.exe"]), Route(10808, ["b.exe"]), Route(DIRECT, ["c.exe"])])
    rules = c["route"]["rules"]
    assert rules[0] == {"action": "sniff"}
    assert rules[1] == {"protocol": "dns", "action": "hijack-dns"}
    assert rules[2]["outbound"] == DIRECT and len(rules[2]["process_path_regex"]) == 2
    assert [r.get("outbound", r["action"]) for r in rules[3:]] == ["port-10808", "reject", "port-10808", DIRECT]
    assert c["outbounds"] == [
        {"type": "socks", "tag": "port-10808", "server": "127.0.0.1", "server_port": 10808, "version": "5"},
        {"type": "direct", "tag": DIRECT}]
    assert c["route"]["final"] == DIRECT
    assert c["experimental"]["clash_api"] == {"external_controller": "127.0.0.1:9090", "secret": "s3cr3t"}
    assert c["inbounds"][0]["auto_route"] and c["inbounds"][0]["strict_route"]
    assert len(c["inbounds"][0]["address"]) == 2
    assert "route_exclude_address" not in c["inbounds"][0]


def test_ipv6_modes():
    """Без маршрута IPv6 адрес IPv6 остаётся (иначе strict_route закрывает ::1), но IPv6 в TUN не идёт."""
    local = singconf.config([], DIRECT, [], 1, "", ipv6=singconf.IPV6_LOCAL)
    assert len(local["inbounds"][0]["address"]) == 2 and local["inbounds"][0]["strict_route"]
    assert local["inbounds"][0]["route_exclude_address"] == ["::/0"]
    assert local["dns"]["strategy"] == "ipv4_only" and "inet6_range" not in local["dns"]["servers"][1]
    assert {"query_type": ["AAAA"], "action": "predefined", "rcode": "NOERROR"} in local["dns"]["rules"]
    off = singconf.config([], DIRECT, [], 1, "", ipv6=singconf.IPV6_OFF)["inbounds"][0]
    assert off["address"] == ["172.19.0.1/30"] and off["strict_route"] and "route_exclude_address" not in off


def test_dns_fakeip():
    """A/AAAA — FakeIP (домен резолвится по маршруту приложения), локальные имена — настоящие, остальное — local."""
    c = singconf.config([], 10808, [], 1, "")
    dns = c["dns"]
    assert [x["tag"] for x in dns["servers"]] == ["local", "fakeip"] and dns["final"] == "local"
    assert dns["rules"][0]["server"] == "local" and "msftncsi.com" in dns["rules"][0]["domain_suffix"]
    assert dns["rules"][-1] == {"query_type": ["A", "AAAA"], "server": "fakeip"}
    assert c["route"]["default_domain_resolver"] == "local"
    assert c["experimental"]["cache_file"] == {"enabled": True, "path": "cache.db", "store_fakeip": True}


def test_rule_outbounds_by_id():
    """У правила с id свой outbound: Clash API отдаёт его тег в chains соединения."""
    c = singconf.config([Route(10808, ["a.exe"], id="a"), Route(10808, ["b.exe"], id="b"), Route(BLOCK, id="x"),
                         Route(DIRECT, ["d.exe"], id="d")], 10808, ["xray.exe"], 1, "", default_id="others")
    assert [r.get("outbound", r["action"]) for r in c["route"]["rules"][3:]] == ["rule-a", "rule-b", "reject", "rule-d"]
    assert c["outbounds"] == [
        {"type": "socks", "tag": "rule-a", "server": "127.0.0.1", "server_port": 10808, "version": "5"},
        {"type": "socks", "tag": "rule-b", "server": "127.0.0.1", "server_port": 10808, "version": "5"},
        {"type": "direct", "tag": "rule-d"},
        {"type": "socks", "tag": "rule-others", "server": "127.0.0.1", "server_port": 10808, "version": "5"},
        {"type": "direct", "tag": DIRECT}]
    assert c["route"]["final"] == "rule-others" and c["route"]["rules"][2]["outbound"] == DIRECT
    assert singconf.config([], BLOCK, [], 1, "", default_id="o")["route"]["final"] == DIRECT


def test_default_block_is_last_reject():
    rules = _cfg([Route(DIRECT, ["a.exe"])], default=BLOCK)["route"]["rules"]
    assert rules[-1] == {"action": "reject"} and rules[-2]["outbound"] == DIRECT


def test_default_port_is_final_outbound():
    c = _cfg([Route(DIRECT, ["a.exe"])], default=10900)
    assert c["route"]["final"] == "port-10900" and c["route"]["rules"][-1]["outbound"] == DIRECT
    assert [o["tag"] for o in c["outbounds"]] == ["port-10900", DIRECT]


def test_domains_and_ip_are_and():
    """В одном правиле sing-box domain_suffix и ip_cidr — OR; правило пользователя требует AND."""
    r = singconf._sb_rule(Route(DIRECT, ["a.exe"], ["example.com"], ["1.2.3.0/24"], [443]))
    assert r["type"] == "logical" and r["mode"] == "and"
    main, extra = r["rules"]
    assert main["domain_suffix"] == ["example.com"] and main["port"] == [443] and "ip_cidr" not in main
    assert extra == {"ip_cidr": ["1.2.3.0/24"]}
    assert "type" not in singconf._sb_rule(Route(DIRECT, ip_cidr=["1.2.3.4"]))


def test_empty_rule_matches_everything():
    assert singconf._sb_rule(Route(BLOCK)) == {"action": "reject"}


@pytest.mark.parametrize("proc, path, match", [
    ("claude.exe", r"C:\Users\u\AppData\Local\AnthropicClaude\app-1.2\claude.exe", True),
    ("claude.exe", r"C:\Apps\Claude.EXE", True),
    ("claude.exe", r"C:\Apps\myclaude.exe", False),
    ("xray", "/usr/local/bin/xray", True),
    (r"C:\Program Files\App (x86)\a+b.exe", r"c:\program files\app (x86)\a+b.exe", True),
    (r"C:\Program Files\App (x86)\a+b.exe", r"D:\Program Files\App (x86)\a+b.exe", False),
])
def test_process_regex(proc, path, match):
    # синтаксис Python re здесь совпадает с RE2 (Go): экранирование пунктуации, (?i), классы
    assert bool(re.search(singconf._process_regex(proc), path)) == match


def test_port_items():
    assert singconf.port_items([443, "80", "8000-9000", "1000:2000", ":1024", "60000:"]) == (
        [443, 80], ["8000:9000", "1000:2000", ":1024", "60000:"])
    for bad in ("0", "70000", "9000-8000", "x", "-", "1-2-3"):
        with pytest.raises(ValueError):
            singconf.port_items([bad])


def test_check_cidr():
    singconf.check_cidr(["1.2.3.4", "10.0.0.0/8", "fd00::/8", "10.0.0.1/8"])
    with pytest.raises(ValueError):
        singconf.check_cidr(["example.com"])


def test_loglevel():
    assert _cfg([])["log"] == {"level": "warn"}
    assert singconf.config([], DIRECT, [], 1, "", "none")["log"] == {"disabled": True}
