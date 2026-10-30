"""Условия правил в синтаксисе sing-box и их проверка по metadata соединения Clash API."""
import re

import pytest

from engine.singbox import rules
from engine.singbox.rules import MATCH_ALL, conditions


def _cond(processes=(), domains=(), ip_cidr=(), ports=()):
    return conditions(list(processes), list(domains), list(ip_cidr), list(ports))


def test_conditions_and_or():
    """В одном правиле sing-box domain_suffix и ip_cidr — OR; правило пользователя требует AND."""
    (r,) = _cond(["a.exe"], ["example.com"], ["1.2.3.0/24"], [443])
    assert r["type"] == "logical" and r["mode"] == "and"
    main, extra = r["rules"]
    assert main["domain_suffix"] == ["example.com"] and main["port"] == [443] and "ip_cidr" not in main
    assert extra == {"ip_cidr": ["1.2.3.0/24"]}
    assert "type" not in _cond(ip_cidr=["1.2.3.4"])[0]
    assert _cond() == [MATCH_ALL]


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
    assert bool(re.search(rules._process_regex(proc), path)) == match


def test_port_items():
    assert rules.port_items([443, "80", "8000-9000", "1000:2000", ":1024", "60000:"]) == (
        [443, 80], ["8000:9000", "1000:2000", ":1024", "60000:"])
    for bad in ("0", "70000", "9000-8000", "x", "-", "1-2-3"):
        with pytest.raises(ValueError):
            rules.port_items([bad])


def test_check_cidr():
    rules.check_cidr(["1.2.3.4", "10.0.0.0/8", "fd00::/8", "10.0.0.1/8"])
    with pytest.raises(ValueError):
        rules.check_cidr(["example.com"])


@pytest.mark.parametrize("rule, meta, match", [
    ({"process_path_regex": [rules._process_regex("a.exe")]}, {"processPath": "/opt/a.exe (root)"}, True),
    ({"process_path_regex": [rules._process_regex("a.exe")]}, {"processPath": r"C:\\x\\ba.exe"}, False),
    ({"domain_suffix": ["a.com"]}, {"host": "WWW.A.com"}, True),
    ({"domain_suffix": ["a.com"]}, {"host": "a.com"}, True),
    ({"domain_suffix": ["a.com"]}, {"host": "ba.com"}, False),
    ({"domain_suffix": [".a.com"]}, {"host": "a.com"}, False),
    ({"domain_suffix": ["a.com"]}, {"host": "", "destinationIP": "1.2.3.4"}, False),
    ({"ip_cidr": ["10.0.0.0/8"]}, {"destinationIP": "10.1.2.3"}, True),
    ({"ip_cidr": ["10.0.0.0/8"]}, {"destinationIP": "::1"}, False),
    ({"port": [443], "port_range": [":80"]}, {"destinationPort": "443"}, False),  # поля — AND
    ({"port_range": ["8000:9000", "60000:"]}, {"destinationPort": "60001"}, True),
    (MATCH_ALL, {"network": "udp"}, True),
    ({"type": "logical", "mode": "and", "rules": [{"domain_suffix": ["a.com"]}, {"ip_cidr": ["1.2.3.0/24"]}]},
     {"host": "a.com", "destinationIP": "1.2.3.4"}, True),
])
def test_matches(rule, meta, match):
    assert rules.matches(rule, meta) == match
