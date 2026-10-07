"""Меню значка в трее: состояние групп, приложения с правилами и куда перевести каждое. Собирается в потоке трея
при каждом открытии (wintray.Tray) — только чтение состояния; действия уходят в окно событием "tray"."""
from __future__ import annotations

from app.controller import Controller
from app.state.models import GROUP, Rule
from engine.singconf import BLOCK, DIRECT
from .kit.texts import T
from .kit.theme import GREEN, ping_text, plain, split_flag
from .present import action_name, group_status, group_title, rule_target, rule_title


def tray_menu(ctrl: Controller) -> list:
    store = ctrl.store
    running = sum(group_status(ctrl, g)[1] == GREEN for g in store.groups)
    items: list = [(T.tray.title.format(n=running), None), None]
    for r in list(store.rules):
        items.append((f"{plain(rule_title(r))}\t{plain(rule_target(ctrl, r)['target'])}", _routes(ctrl, r)))
    if store.rules:
        items.append(None)
    on = any(g.enabled for g in store.groups)
    items += [(T.tray.stop_all if on else T.tray.start_all, "stop_all" if on else "start_all"),
              (T.tray.show, "show"), (T.tray.exit, "exit")]
    return items


def _routes(ctrl: Controller, r: Rule) -> list:
    """Подменю приложения: группы (сервер и пинг или «выключена»), автогруппы, напрямую, блок."""
    store = ctrl.store
    current = r.group_id if r.action == GROUP else ""
    items: list = []
    for g in store.groups.manual():
        srv = store.catalog.resolve(g)
        if g.enabled and srv:
            detail = " · ".join(x for x in (split_flag(srv.name)[1], ping_text(ctrl.pings.ms.get(srv.id, False))[0])
                                if x)
        else:
            detail = T.status.off
        items.append((f"{plain(group_title(g))}\t{plain(detail)}", ("route", r.id, "group", g.id), g.id == current))
    for g in store.groups.auto():
        items.append((f"{plain(group_title(g))}\t{T.rules.auto}", ("route", r.id, "group", g.id), g.id == current))
    items += [None, (action_name(DIRECT), ("route", r.id, "action", DIRECT), r.action == DIRECT),
              (action_name(BLOCK), ("route", r.id, "action", BLOCK), r.action == BLOCK)]
    return items
