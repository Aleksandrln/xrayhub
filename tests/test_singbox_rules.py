"""Проверка условий правил: порты, адреса и подсети."""
import pytest

from engine.singbox import rules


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
