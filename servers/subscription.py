"""Загрузка подписок."""
from __future__ import annotations

import platform
import urllib.request

from .links import Server, parse_text

DEFAULT_UA = "Happ/4.2.1"


def fetch(url: str, user_agent: str, hwid: str = "", timeout: float = 20) -> tuple[list[Server], list[str]]:
    """Серверы и ошибки разбора. hwid пустой — заголовки x-hwid не отправляются."""
    headers = {"User-Agent": user_agent, "Accept": "*/*"}
    if hwid:
        # Заголовки, которые Remnawave использует для лимита устройств (HWID device limit).
        headers.update({
            "x-hwid": hwid,
            "x-device-os": platform.system() or "Windows",
            "x-ver-os": platform.release(),
            "x-device-model": platform.node() or "PC",
        })
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read().decode("utf-8", errors="replace")
    return parse_text(body)
