"""Проверка условий правил: порты, адреса и подсети."""
import pytest

from engine.singbox import rules


def test_port_ranges():
    assert rules.port_ranges([443, "8000-9000", "80", "1000:2000", ":1024", "60000:"]) == [
        (443, 443), (8000, 9000), (80, 80), (1000, 2000), (1, 1024), (60000, 65535)]
    for bad in ("0", "70000", "9000-8000", "x", "", "-", "1-2-3"):
        with pytest.raises(ValueError):
            rules.port_ranges([bad])


def test_check_cidr():
    rules.check_cidr(["1.2.3.4", "10.0.0.0/8", "fd00::/8", "10.0.0.1/8"])
    with pytest.raises(ValueError):
        rules.check_cidr(["example.com"])
