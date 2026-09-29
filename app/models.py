"""Данные состояния: настройки, подписки, привязки портов. Сериализуются в JSON как есть (asdict)."""
from __future__ import annotations

import platform
import uuid
from dataclasses import dataclass, field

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

    @property
    def listen(self) -> str:
        return "0.0.0.0" if self.listen_lan else "127.0.0.1"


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
class Binding:
    """Локальный порт → сервер. Сервер ищется по id, после обновления подписки — по имени."""
    port: int
    sub_id: str
    server_id: str = ""
    server_name: str = ""
    enabled: bool = False
    id: str = field(default_factory=_new_id)
