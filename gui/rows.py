"""Пункты меню, боковых списков и окна цели правила: сервер, группа, «Новая группа…»; цель правила."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from app.state.models import GROUP, Group, Rule
from common.parser.models import Server
from common.texts import T
from gui.kit.menu import Item
from gui.kit.theme import GREEN, GREY, ping_text, plain, split_flag
from gui.present import apps_text, group_title

if TYPE_CHECKING:
    from app.controller import Controller


def server_entry(ctrl: Controller, srv: Server) -> dict:
    """Поля пункта сервера: флаг (без страны — глобус), имя, пинг справа."""
    cc, name = split_flag(srv.name)
    ping, tone = ping_text(ctrl.pings.ms.get(srv.id, False))
    return {"text": name or srv.name, "flag": cc, "icon": "" if cc else "globe", "right": ping, "right_tone": tone}


def group_entry(ctrl: Controller, g: Group) -> dict:
    """Поля пункта группы: точка состояния, имя, «рабочий сервер · выключена · N приложений», порт справа."""
    srv = ctrl.store.catalog.resolve(g)
    n = len(ctrl.store.rules.apps_in(g))
    detail = (split_flag(srv.name)[1] if srv else T.status.empty, "" if g.enabled else T.status.off,
              apps_text(n) if n else "")
    return {"text": plain(group_title(g)), "dot": GREEN if ctrl.ports.group_up(g) else GREY,
            "detail": plain(" · ".join(x for x in detail if x)), "right": f":{g.port}" if g.port else "",
            "right_tone": GREY}


def new_group_item(on_new: Callable[[], None], panel: bool = True) -> Item:
    """«Новая группа…»: on_new открывает панель серверов; panel — рядом с меню (стрелка у пункта), иначе вместо
    бокового списка, где стоит пункт."""
    return Item(T.target.new_group, on_new, "plus", panel=panel)


def rule_choice(r: Rule | None) -> tuple[str, str]:
    """Цель правила для окна цели: (действие, id группы); без правила — ничего не выбрано."""
    return (r.action, r.group_id if r.action == GROUP else "") if r else ("", "")

