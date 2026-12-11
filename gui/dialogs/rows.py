"""Пункты серверов в списках целей и панели серверов."""
from __future__ import annotations

from typing import TYPE_CHECKING

from common.parser.models import Server
from gui.kit.theme import ping_text, split_flag

if TYPE_CHECKING:
    from app.controller import Controller


def server_entry(ctrl: Controller, srv: Server, detail: str = "") -> dict:
    """Поля пункта сервера: флаг (без страны — глобус), имя, пояснение, пинг справа."""
    cc, name = split_flag(srv.name)
    ping, tone = ping_text(ctrl.pings.ms.get(srv.id, False))
    return {"text": name or srv.name, "flag": cc, "icon": "" if cc else "globe", "detail": detail, "right": ping,
            "right_tone": tone}

