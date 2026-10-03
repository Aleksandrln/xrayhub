"""Строки списков целей и серверов (TargetRow в dialogs.slint)."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from common.parser.models import Server
from gui.kit.flags import flag
from gui.kit.theme import GREY, ping_text, split_flag

if TYPE_CHECKING:
    from app.controller import Controller


def target_row(**fields: object) -> dict:
    """Строка TargetRow: по умолчанию — цель без пояснения."""
    return {"kind": "item", "title": "", "detail": "", "right": "", "right_tone": GREY, "dot_tone": "",
            "flag": flag(""), "has_flag": False, "current": False, "note": "", "disabled": False,
            "collapsed": False, "warn": ""} | fields


def server_row(ctrl: Controller, srv: Server, detail: str = "", **fields: object) -> dict:
    """Строка сервера: флаг, имя, пинг."""
    cc, name = split_flag(srv.name)
    ping, tone = ping_text(ctrl.pings.ms.get(srv.id, False))
    return target_row(title=name or srv.name, detail=detail, right=ping, right_tone=tone, flag=flag(cc),
                      has_flag=True, **fields)


def row_height(row: dict) -> int:
    """Высота строки TargetItem (dialogs.slint)."""
    if row["kind"] in ("label", "sep"):
        return 26 if row["kind"] == "label" else 9
    if row["kind"] in ("more", "head"):
        return 34
    return 36 if not row["detail"] and row["has_flag"] else 44


def fastest(ctrl: Controller, n: int, skip: Callable[[Server], bool]) -> list[Server]:
    """n доступных серверов всех подписок с наименьшим пингом."""
    store, pings = ctrl.store, ctrl.pings.ms
    alive = [s for sid in store.sources() for s in store.servers.get(sid, [])
             if isinstance(pings.get(s.id), int) and pings[s.id] >= 0 and not skip(s)]
    return sorted(alive, key=lambda s: pings[s.id])[:n]
