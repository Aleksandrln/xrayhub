"""Данные состояния: настройки, подписки, группы, привязки портов. Сериализуются в JSON как есть (asdict)."""
from __future__ import annotations

import platform
import secrets
import uuid
from dataclasses import dataclass, field

from common import loopback
from engine.singconf import BLOCK, DIRECT
from engine.xrayconf import DEFAULT_PROBE_URL

DEFAULT_UA = "Happ/4.2.1"


def _new_id() -> str:
    return uuid.uuid4().hex[:8]


@dataclass
class Settings:
    xray_path: str = ""
    listen_lan: bool = False  # 0.0.0.0 вместо 127.0.0.1
    probe_url: str = DEFAULT_PROBE_URL
    loglevel: str = "warning"
    first_port: int = 10808
    close_to_tray: bool = True
    singbox_path: str = ""
    routing_enabled: bool = False
    default_action: str = DIRECT     # DIRECT / BLOCK: трафик, не попавший под правила
    clash_api_port: int = 9090
    clash_api_secret: str = field(default_factory=lambda: secrets.token_hex(16))

    @property
    def listen(self) -> str:
        return "0.0.0.0" if self.listen_lan else loopback.HOST


# Поля Settings, которые задают конфиг ядра: их смена требует перезапуска.
CORE_SETTINGS = ("xray_path", "listen_lan", "loglevel", "probe_url")


@dataclass
class Subscription:
    name: str
    url: str
    user_agent: str = DEFAULT_UA
    hwid: str = ""  # пусто — заголовки x-hwid не отправляются
    id: str = field(default_factory=_new_id)

    @property
    def headers(self) -> dict[str, str]:
        """Заголовки запроса подписки."""
        headers = {"User-Agent": self.user_agent, "Accept": "*/*"}
        if self.hwid:
            # Заголовки, которые Remnawave использует для лимита устройств (HWID device limit).
            headers.update({
                "x-hwid": self.hwid,
                "x-device-os": platform.system() or "Windows",
                "x-ver-os": platform.release(),
                "x-device-model": platform.node() or "PC",
            })
        return headers


@dataclass
class Member:
    """Серверы группы из одной подписки: вся подписка (server_id пуст) или один её сервер.
    Сервер ищется по id, после обновления подписки — по имени."""
    sub_id: str
    server_id: str = ""
    server_name: str = ""
    last_id: str = ""    # подписка целиком: её сервер, последним выбранный в группе
    last_name: str = ""


@dataclass
class Group:
    """Набор серверов, из которых работает один — выбранный. Порты (Binding) ссылаются на группу."""
    name: str
    members: list[Member] = field(default_factory=list)
    server_id: str = ""
    server_name: str = ""
    id: str = field(default_factory=_new_id)


@dataclass
class Binding:
    """Локальный порт → группа."""
    port: int
    group_id: str
    enabled: bool = False
    id: str = field(default_factory=_new_id)


# Rule.action
PORT = "port"


@dataclass
class Rule:
    """Правило маршрутизации по приложениям. Условия — AND, значения внутри списка — OR.
    action: PORT (порт по port_id = Binding.id), DIRECT или BLOCK; on_port_down — DIRECT или BLOCK,
    если порт выключен, удалён или не поднят."""
    name: str = ""
    processes: list[str] = field(default_factory=list)  # имена exe или полные пути
    domains: list[str] = field(default_factory=list)    # суффиксы доменов
    ip_cidr: list[str] = field(default_factory=list)
    ports: list[int | str] = field(default_factory=list)  # порты и диапазоны назначения
    action: str = DIRECT
    port_id: str = ""
    on_port_down: str = BLOCK
    enabled: bool = True
    id: str = field(default_factory=_new_id)
