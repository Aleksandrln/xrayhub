"""Данные состояния: настройки, подписки, группы, правила. Сериализуются в JSON как есть (asdict)."""
from __future__ import annotations

import hashlib
import platform
import secrets
import uuid
from dataclasses import dataclass, field, fields
from typing import Self

from common import loopback, winapi
from engine.routing.plan import BLOCK, DIRECT
from engine.xray.config import DEFAULT_PROBE_URL

DEFAULT_UA = "Happ/4.2.1"

# Поля Settings, которые задают конфиг ядра: их смена требует перезапуска.
CORE_SETTINGS = ("xray_path", "loglevel", "probe_url")

# Rule.action
GROUP = "group"

OTHERS = "others"  # Rule.id «Все остальные»: правило без условий после всех (RuleList.others)


def new_id() -> str:
    return uuid.uuid4().hex[:8]


def unique_name(name: str, taken: set[str]) -> str:
    """Занятое имя получает номер: «Группа (2)»."""
    base, i = name, 2
    while name in taken:
        name, i = f"{base} ({i})", i + 1
    return name


def device_hwid() -> str:
    """HWID этого компьютера для новой подписки: 16 hex из хеша MachineGuid Windows (вне Windows — MAC). Не меняется
    при переустановке программы — панель с лимитом устройств не считает компьютер новым устройством."""
    seed = winapi.machine_guid() or str(uuid.getnode())
    return hashlib.sha256(seed.encode()).hexdigest()[:16]


def _header_value(value: str, default: str) -> str:
    """Только печатные ASCII: http.client кодирует заголовки в latin-1, а имя компьютера бывает кириллицей."""
    return "".join(c for c in value if " " <= c <= "~").strip(" -_.") or default


@dataclass
class _Record:
    @classmethod
    def from_dict(cls, d: dict) -> Self:
        """Из словаря state.json: незнакомые поля отбрасываются, отсутствующие получают значения по умолчанию."""
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})


@dataclass
class Settings(_Record):
    xray_path: str = ""
    listen_lan: bool = False  # 0.0.0.0 вместо 127.0.0.1
    port_login: str = "xrayhub"  # логин и пароль — одни на все порты групп
    port_password: str = ""  # "" — порты без пароля
    probe_url: str = DEFAULT_PROBE_URL
    ip_url: str = "https://www.cloudflare.com/cdn-cgi/trace"  # «Узнать IP», формат ответа — actions.probe._parse_ip
    loglevel: str = "warning"
    first_port: int = 10808
    close_to_tray: bool = True
    singbox_path: str = ""
    routing_enabled: bool = True
    clash_api_port: int = 9090
    clash_api_secret: str = field(default_factory=lambda: secrets.token_hex(16))
    on_port_down: str = BLOCK  # вместо группы правила, если её нет или её сервер не поднят
    children: bool = False  # TUN: правило приложений с Rule.children — и для их потомков (Children)
    block_unknown: bool = True  # TUN: отказ невиданной программе вместо «Все остальные», пока действует children
    process_poll: float = 2.0  # с: опрос процессов (Children) для children и block_unknown
    auto_refresh: bool = True  # обновлять подписки по расписанию (Loader.due)
    revive_udp: bool = False  # TUN: UDP «Блокировать» — в отказ xray, сеанс закрывается после снятия
    language: str = ""  # код файла locales/, '' — язык ОС (common.texts.resolve)
    debug: bool = False  # только в state.json: страница «Адреса и сети», строка «Лога» о времени запуска

    @property
    def listen(self) -> str:
        return "0.0.0.0" if self.listen_lan else loopback.HOST

    @property
    def port_auth(self) -> tuple[str, str] | None:
        """Логин и пароль портов групп; None — порты без пароля."""
        return (self.port_login, self.port_password) if self.port_password else None


@dataclass
class SubInfo(_Record):
    """Что панель сообщила о подписке в заголовках ответа; 0 — не сообщила."""
    used: int = 0         # байт
    total: int = 0        # байт
    expire: float = 0     # time.time() окончания
    interval: float = 0   # ч: как часто обновлять


@dataclass
class Subscription(_Record):
    name: str
    url: str
    user_agent: str = DEFAULT_UA
    hwid: str = ""  # пусто — заголовки x-hwid не отправляются
    updated: float = 0  # time.time() последней загрузки серверов, 0 — не загружалась
    info: SubInfo = field(default_factory=SubInfo)
    id: str = field(default_factory=new_id)

    @classmethod
    def from_dict(cls, d: dict) -> Self:
        """info не словарём — пустой."""
        info = d.get("info")
        return super().from_dict(d | {"info": SubInfo.from_dict(info if isinstance(info, dict) else {})})

    @property
    def headers(self) -> dict[str, str]:
        """Заголовки запроса подписки."""
        headers = {"User-Agent": self.user_agent, "Accept": "*/*"}
        if self.hwid:
            # Заголовки, которые Remnawave использует для лимита устройств (HWID device limit).
            headers.update({
                "x-hwid": self.hwid,
                "x-device-os": _header_value(platform.system(), "Windows"),
                "x-ver-os": _header_value(platform.release(), ""),
                "x-device-model": _header_value(platform.node(), "PC"),
            })
        return headers


@dataclass
class Ref(_Record):
    """Сервер подписки в группе — по id. Ключ (Server.key) и имя — последние известные: по ним ссылку группы из
    архива находит Catalog.relink, имя показывается, когда сервера нет."""
    sub_id: str
    server_id: str
    key: str = ""
    name: str = ""


@dataclass
class Group(_Record):
    """Закреплённые серверы и один свободный, из них работает один (working — id сервера ссылки),
    enabled — группа включена. port — локальный порт группы (SOCKS5 + HTTP) для программ с прокси; 0 — порта нет,
    работают только правила приложений. Свободный и закреплённые не пересекаются. auto_port — группа создана
    программой под приложения: удаляется, когда на неё не ссылается ни одно правило; порт, включённый или заданный
    пользователем, снимает. locked — серверы и рабочий
    не меняются (замок карточки).
    resume — была включена до «Выключить все»: «Включить все» включает такие."""
    name: str
    pinned: list[Ref] = field(default_factory=list)
    free: Ref | None = None
    working: str = ""
    port: int = 0
    enabled: bool = False
    resume: bool = False
    auto_port: bool = False
    locked: bool = False
    id: str = field(default_factory=new_id)

    @classmethod
    def from_dict(cls, d: dict) -> Self:
        """pinned не списком — пустой, free не словарём — нет."""
        pinned, free = d.get("pinned"), d.get("free")
        return super().from_dict(d | {"pinned": [Ref.from_dict(r) for r in pinned] if isinstance(pinned, list) else [],
                                      "free": Ref.from_dict(free) if isinstance(free, dict) else None})

    @property
    def refs(self) -> list[Ref]:
        """Закреплённые, затем свободный."""
        return self.pinned + ([self.free] if self.free else [])

    def ref(self, server_id: str) -> Ref | None:
        return next((r for r in self.refs if r.server_id == server_id), None)

    def drop(self, ref: Ref) -> None:
        """Убрать сервер; ушёл рабочий — рабочим становится первый закреплённый, иначе свободный."""
        if ref is self.free:
            self.free = None
        else:
            self.pinned = [r for r in self.pinned if r is not ref]
        if self.working == ref.server_id:
            self.working = next((r.server_id for r in self.refs), "")
        if not self.working:
            self.enabled = False


@dataclass
class View(_Record):
    """Вид главного окна. grouping — разделы списка серверов: sub, country, proto, none (другое — sub);
    sort — "", name, ping, source, с «-» — по убыванию (пусто — порядок подписки)."""
    grouping: str = "sub"
    sort: str = ""
    alive: bool = False           # в списке только серверы, ответившие на пинг

    def __post_init__(self) -> None:
        if self.grouping not in ("sub", "country", "proto", "none"):
            self.grouping = "sub"


@dataclass
class Rule(_Record):
    """Правило маршрутизации: приложения (processes, других условий нет) или адреса и сети (хосты, IP, порты — AND,
    значения внутри списка — OR). action: GROUP (группа group_id), DIRECT или BLOCK; группа не работает —
    Settings.on_port_down. Правило адресов и сетей действует на трафик TUN (via_tun) и портов групп (via_ports);
    правило приложений — только TUN: приложение видит только sing-box. children — правило приложений действует
    и на процессы, которые они запускают (app/services/children.py)."""
    name: str = ""
    processes: list[str] = field(default_factory=list)  # имена exe или полные пути
    domains: list[str] = field(default_factory=list)    # суффиксы доменов
    ip_cidr: list[str] = field(default_factory=list)
    ports: list[int | str] = field(default_factory=list)  # порты и диапазоны назначения
    action: str = DIRECT
    group_id: str = ""
    enabled: bool = True
    via_tun: bool = True
    via_ports: bool = False
    children: bool = False
    id: str = field(default_factory=new_id)

    @property
    def single_app(self) -> bool:
        """Правило одного приложения."""
        return len(self.processes) == 1
