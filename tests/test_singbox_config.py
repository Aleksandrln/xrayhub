"""Конфиг sing-box: выход в роутер, DNS, IPv6."""
from engine.singbox.config import IPv6, config


def test_everything_goes_to_router():
    c = config()
    assert c["route"]["final"] == "router" and c["route"]["find_process"]
    assert c["route"]["rules"] == [{"action": "sniff"}, {"protocol": "dns", "action": "hijack-dns"}]
    assert c["outbounds"] == [{"type": "xrayhub", "tag": "router"}, {"type": "direct", "tag": "direct"}]
    tun = c["inbounds"][0]
    assert tun["auto_route"] and tun["strict_route"] and len(tun["address"]) == 2
    assert "route_exclude_address" not in tun


def test_ipv6_modes():
    """Без маршрута IPv6 адрес IPv6 остаётся (иначе strict_route закрывает ::1), но IPv6 в TUN не идёт."""
    local = config(ipv6=IPv6.LOCAL)
    assert len(local["inbounds"][0]["address"]) == 2 and local["inbounds"][0]["strict_route"]
    assert local["inbounds"][0]["route_exclude_address"] == ["::/0"]
    assert local["dns"]["strategy"] == "ipv4_only" and "inet6_range" not in local["dns"]["servers"][1]
    assert {"query_type": ["AAAA"], "action": "predefined", "rcode": "NOERROR"} in local["dns"]["rules"]
    off = config(ipv6=IPv6.OFF)["inbounds"][0]
    assert off["address"] == ["172.19.0.1/30"] and off["strict_route"] and "route_exclude_address" not in off


def test_dns_fakeip():
    """A/AAAA — FakeIP (домен резолвится по маршруту приложения), локальные имена — настоящие, остальное — local."""
    c = config()
    dns = c["dns"]
    assert [x["tag"] for x in dns["servers"]] == ["local", "fakeip"] and dns["final"] == "local"
    assert dns["rules"][0]["server"] == "local" and "msftncsi.com" in dns["rules"][0]["domain_suffix"]
    assert dns["rules"][-1] == {"query_type": ["A", "AAAA"], "server": "fakeip"}
    assert c["route"]["default_domain_resolver"] == "local"
    assert c["experimental"] == {"cache_file": {"enabled": True, "path": "cache.db", "store_fakeip": True}}


def test_loglevel():
    assert config()["log"] == {"level": "warn"}
    assert config(loglevel="none")["log"] == {"disabled": True}
