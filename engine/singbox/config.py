"""Конфиг sing-box (1.14): TUN перехватывает трафик, правила по приложениям раскладывают его по портам xray,
direct или reject. Конфиг — раскладка layout.Layout: слоты правил, их условия и выходы меняются без
перезапуска (engine.routing.live). Синтаксис — sing-box 1.14 (rule actions, DNS-серверы формата 1.12).

DNS — FakeIP (_Dns): домен резолвится по маршруту приложения, а не там, куда шлёт запросы служба DNS Windows.

Порядок route.rules фиксирован: sniff → hijack-dns → свои процессы (xray, sing-box) в direct → слоты правил (отказ
по slot-i-block, _block_rules, затем selector по slot-i) → отказ неизвестной программе (_unknown_rules) → отказ
«Все остальные» по slot-others-block → final — selector «Все остальные».

Отказ решается после установки соединения: отказ pre-match sing-tun запоминает для потока (адрес и порт программы
и назначения), пока по нему идут пакеты, — UDP-сокет программы оставался бы глухим и после снятия отказа. TCP
pre-match останавливает sniff, reject — сброс, новое подключение проверяется заново. UDP pre-match идёт по первому
пакету через все правила; route в REFUSE (VLESS, не L3) его останавливает. REFUSE — хаб xray, там blackhole: сеанс
держится, пакеты отбрасываются; снятый отказ — сеанс закрывает engine.routing (Reconnect, LiveRules.known).
"""
from __future__ import annotations

from enum import Enum

from common import loopback
from .layout import DIRECT, KNOWN, OTHERS, REFUSE, REVIVE, Layout, Slot, allow_tag, block_tag, slot_user
from .rules import process_rule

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


def _slot_outbounds(lay: Layout, slot: Slot) -> list[dict]:
    """VLESS в хаб xray с пользователем слота и selector: xr или direct. default — xr: до выбора через Clash API
    трафик слота уходит в хаб, а там пользователь без порта отклоняется. packet_encoding xudp — UDP так, как его
    ждёт xray."""
    xr = {"type": "vless", "tag": lay.xr(slot), "server": loopback.HOST, "server_port": lay.upstream_port,
          "uuid": loopback.user_id(lay.upstream_secret, slot_user(slot)), "packet_encoding": "xudp"}
    sel = {"type": "selector", "tag": lay.sel(slot), "outbounds": [lay.xr(slot), DIRECT], "default": lay.xr(slot),
           "interrupt_exist_connections": False}
    return [xr, sel]


def _rule_set(lay: Layout, tag: str) -> dict:
    return {"type": "local", "tag": tag, "format": "source", "path": lay.path(tag)}


def _refuse(lay: Layout) -> dict:
    """VLESS в хаб с пользователем loopback.REFUSE_USER: у него нет правил, xray отдаёт его первому outbound —
    blackhole. UDP там отбрасывается, сеанс держится, пока идут пакеты (в 26.11.9 — до 30–90 с тишины)."""
    return {"type": "vless", "tag": REFUSE, "server": loopback.HOST, "server_port": lay.upstream_port,
            "uuid": loopback.user_id(lay.upstream_secret, loopback.REFUSE_USER), "packet_encoding": "xudp"}


def _block_rules(tag: str) -> list[dict]:
    """Отказ по rule-set tag: UDP при непустом REVIVE — в REFUSE, остальное — reject."""
    udp = [{"rule_set": tag}, {"network": ["udp"]}, {"rule_set": REVIVE}]
    return [{"type": "logical", "mode": "and", "rules": udp, "action": "route", "outbound": REFUSE},
            {"rule_set": tag, "action": "reject"}]


def _unknown_rules() -> list[dict]:
    """Соединение, не подошедшее ни под одно правило, от программы, которой нет в KNOWN, — отказ (UDP — всегда
    в REFUSE): только что запущенный потомок приложения правила не уходит в «Все остальные», пока XrayHub не занёс
    его в правило предка. Процесс не найден (process_path пуст) — не трогается. Настройка выключена — KNOWN подходит
    под любую программу."""
    unknown = [{"process_path_regex": [".+"]}, {"rule_set": KNOWN, "invert": True}]
    return [{"type": "logical", "mode": "and", "rules": [*unknown, {"network": ["udp"]}],
             "action": "route", "outbound": REFUSE},
            {"type": "logical", "mode": "and", "rules": unknown, "action": "reject"}]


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
    приложения на него sing-box сопоставляет с доменом и отправляет по правилу приложения. Через порт xray уходит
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


def config(lay: Layout, protect: list[str], api_port: int, secret: str, loglevel: str = "warning",
           ipv6: IPv6 = IPv6.ROUTE) -> dict:
    """protect — имена exe, которые всегда идут в direct (xray и сам sing-box: иначе петля). Пути rule-set —
    от каталога конфига: sing-box запускается с -D каталог конфига. find_process — явно: при запуске в rule-set
    может не быть правил по процессам, а sing-box решает, искать ли процесс, по конфигу при запуске."""
    slots = range(lay.slots)
    rules = [
        {"action": "sniff"},
        {"protocol": "dns", "action": "hijack-dns"},
        process_rule(protect) | {"action": "route", "outbound": DIRECT},
    ]
    for s in slots:
        rules += [*_block_rules(block_tag(s)), {"rule_set": allow_tag(s), "action": "route", "outbound": lay.sel(s)}]
    rules += [*_unknown_rules(), *_block_rules(block_tag(OTHERS))]
    level = _LEVELS.get(loglevel)
    return {
        "log": {"level": level} if level else {"disabled": True},
        "dns": _Dns.config(ipv6),
        "inbounds": [_Tun.inbound(ipv6)],
        "outbounds": [*(o for s in lay.keys for o in _slot_outbounds(lay, s)), {"type": "direct", "tag": DIRECT},
                      _refuse(lay)],
        "route": {"auto_detect_interface": True, "find_process": True,
                  "rule_set": [*(_rule_set(lay, t) for s in slots for t in (block_tag(s), allow_tag(s))),
                               _rule_set(lay, block_tag(OTHERS)), _rule_set(lay, KNOWN),
                               _rule_set(lay, REVIVE)],
                  "rules": rules, "final": lay.sel(OTHERS), "default_domain_resolver": "local"},
        "experimental": {"clash_api": {"external_controller": loopback.addr(api_port), "secret": secret},
                         "cache_file": {"enabled": True, "path": _CACHE_FILE, "store_fakeip": True}},
    }
