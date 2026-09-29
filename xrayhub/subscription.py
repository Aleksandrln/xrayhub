"""Загрузка подписок."""
from __future__ import annotations

import platform
import urllib.request
from dataclasses import asdict, dataclass, field
import uuid

from .links import Server, parse_text

DEFAULT_UA = "Happ/4.2.1"


@dataclass
class Subscription:
    name: str
    url: str
    user_agent: str = DEFAULT_UA
    hwid: str = ""               # пусто — заголовки x-hwid не отправляются
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Subscription":
        return cls(**d)


def fetch(sub: Subscription, timeout: float = 20) -> tuple[list[Server], list[str]]:
    headers = {"User-Agent": sub.user_agent, "Accept": "*/*"}
    if sub.hwid:
        # Заголовки, которые Remnawave использует для лимита устройств (HWID device limit).
        headers.update({
            "x-hwid": sub.hwid,
            "x-device-os": platform.system() or "Windows",
            "x-ver-os": platform.release(),
            "x-device-model": platform.node() or "PC",
        })
    req = urllib.request.Request(sub.url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read().decode("utf-8", errors="replace")
    servers, errors = parse_text(body)
    for s in servers:
        s.source = sub.id
    return servers, errors
