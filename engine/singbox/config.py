"""Конфиг sing-box (1.14) для xrayhub-router: TUN перехватывает трафик, DNS — FakeIP, весь трафик — в outbound
router. Куда идёт соединение, решает он по правилам XrayHub, их задаёт команда apply (engine.routing.plan): конфиг
от правил и групп не зависит.
"""
from __future__ import annotations

from enum import Enum

_CACHE_FILE = "cache.db"  # рядом с конфигом (sing-box запускается с -D каталог конфига): соответствие FakeIP → домен
# Домены с настоящими адресами: локальные имена и проверка интернета Windows (NCSI сверяет адрес dns.msftncsi.com).
_REAL_SUFFIXES = ["lan", "local", "localdomain", "home.arpa", "internal", "msftncsi.com", "msftconnecttest.com"]
_LEVELS = {"debug": "debug", "info": "info", "warning": "warn", "error": "error"}  # xray → sing-box


class IPv6(str, Enum):
    """IPv6 у TUN."""
    ROUTE = "route"  # у системы есть маршрут IPv6 в интернет: адрес и маршруты
    LOCAL = "local"  # стек есть, маршрута нет: только адрес
    OFF = "off"      # стека нет: без адреса


class _TunAddr(str, Enum):
    V4 = "172.19.0.1/30"
    V6 = "fdfe:dcba:9876::1/126"


class _FakeIP(str, Enum):
    """Диапазоны адресов FakeIP."""
    V4 = "198.18.0.0/15"
    V6 = "fc00::/18"


class _Tun:
    """Адрес IPv6 нужен и без маршрута IPv6: без него strict_route в Windows запрещает фильтром WFP весь IPv6,
    включая ::1 (localhost). Без маршрута IPv6 в TUN не идёт: direct его не дозвонится, приложение увидело бы
    сброс вместо «сеть недоступна» и не перешло бы на IPv4. С выключенным IPv6 адрес IPv6 не даёт запустить
    sing-box."""

    @staticmethod
    def inbound(ipv6: IPv6) -> dict:
        tun = {"type": "tun", "tag": "tun-in", "address": [_TunAddr.V4] if ipv6 == IPv6.OFF else [*_TunAddr],
               "auto_route": True, "strict_route": True, "stack": "mixed"}
        if ipv6 == IPv6.LOCAL:
            tun["route_exclude_address"] = ["::/0"]
        return tun


class _Dns:
    """Запросы приходят от службы DNS Windows (svchost), не от приложения, поэтому адрес — FakeIP: соединение
    приложения на него sing-box сопоставляет с доменом и отправляет по правилу приложения. В хаб xray уходит
    домен, его резолвит сервер прокси; напрямую — системный DNS из sing-box (default_domain_resolver). Записи HTTPS
    (браузеры) — пустые: иначе они ушли бы напрямую. Соответствие FakeIP → домен хранится в cache_file: после
    перезапуска sing-box адреса из кэша DNS приложений остаются верными."""

    @staticmethod
    def config(ipv6: IPv6) -> dict:
        fake = {"type": "fakeip", "tag": "fakeip", "inet4_range": _FakeIP.V4}
        types = ["A"]
        rules: list[dict] = [{"domain_suffix": _REAL_SUFFIXES, "domain_regex": [r"^[^.]+$"], "server": "local"}]
        if ipv6 == IPv6.ROUTE:
            fake["inet6_range"] = _FakeIP.V6
            types.append("AAAA")
        else:
            rules.append({"query_type": ["AAAA"], "action": "predefined", "rcode": "NOERROR"})
        rules += [{"query_type": ["HTTPS", "SVCB"], "action": "predefined", "rcode": "NOERROR"},
                  {"query_type": types, "server": "fakeip"}]
        dns = {"servers": [{"type": "local", "tag": "local"}, fake], "rules": rules, "final": "local"}
        if ipv6 != IPv6.ROUTE:
            dns["strategy"] = "ipv4_only"  # IPv6 не маршрутизируется: direct резолвит только IPv4
        return dns


def config(loglevel: str = "warning", ipv6: IPv6 = IPv6.ROUTE) -> dict:
    """Пути — от каталога конфига: роутер запускается с -D каталог конфига."""
    level = _LEVELS.get(loglevel)
    return {
        "log": {"level": level} if level else {"disabled": True},
        "dns": _Dns.config(ipv6),
        "inbounds": [_Tun.inbound(ipv6)],
        "outbounds": [{"type": "xrayhub", "tag": "router"}, {"type": "direct", "tag": "direct"}],
        "route": {"auto_detect_interface": True, "find_process": True, "final": "router",
                  "rules": [{"action": "sniff"}, {"protocol": "dns", "action": "hijack-dns"}],
                  "default_domain_resolver": "local"},
        "experimental": {"cache_file": {"enabled": True, "path": _CACHE_FILE, "store_fakeip": True}},
    }
