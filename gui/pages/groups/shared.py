"""Общее для карточек групп и строк автогрупп: адрес порта, состояние, поля строк, пункты меню, тосты с отменой."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from app.actions.autos import AutoChange
from app.state.models import Group
from gui.kit.menu import Item, MenuHead
from gui.kit.texts import T
from gui.kit.theme import ACCENT, GREEN, GREY, RED, YELLOW, ping_text, plain, split_flag
from gui.present import apps_text, group_status, group_title, rule_title

if TYPE_CHECKING:
    from app.controller import Controller
    from gui.window import MainWindow

LOOPBACK = "127.0.0.1"  # адрес порта в меню и при копировании: с этой машины, даже когда порт слушает 0.0.0.0


def address(g: Group) -> str:
    return f"{LOOPBACK}:{g.port}" if g.port else T.groups.no_port


def row_status(ctrl: Controller, g: Group) -> tuple[str, str]:
    """Состояние группы; у автогруппы, сервера которой нет в подписке, — это, а не состояние порта."""
    if g.auto and g.pinned and ctrl.store.catalog.resolve(g) is None:
        return T.groups.auto_missing, RED
    return group_status(ctrl, g)


def base_row(g: Group, tone: str) -> dict:
    """Поля карточки и строки автогруппы: имя, питание, порт."""
    return {"id": g.id, "name": group_title(g), "live": tone == GREEN, "enabled": g.enabled,
            "power_tone": GREY if not g.enabled else tone if tone in (RED, YELLOW) else ACCENT,
            "port": str(g.port) if g.port else ""}


def menu_head(ctrl: Controller, g: Group, *parts: str, on_delete: Callable[[], None] | None = None) -> MenuHead:
    """Шапка меню: имя, состояние как на карточке, адрес порта и parts; on_delete — корзина."""
    status, tone = row_status(ctrl, g)
    return MenuHead(group_title(g), status, tone, " · ".join(x for x in (address(g), *parts) if x), on_delete,
                    T.groups.menu_delete_auto if g.auto else T.groups.menu_delete)


def copy_item(win: MainWindow, g: Group) -> Item | None:
    """«Копировать адрес ▸»: socks5 и http."""
    if not g.port:
        return None
    addr = address(g)
    socks, http = f"socks5://{addr}", f"http://{addr}"
    return Item(T.groups.menu_copy_addr, [
        Item(T.groups.copy_socks.format(addr=addr), lambda: win.on_copy(socks), mono=True),
        Item(T.groups.copy_http.format(addr=addr), lambda: win.on_copy(http), mono=True),
    ], "copy")


def auto_entry(ctrl: Controller, g: Group, full: bool) -> dict:
    """Поля пункта автогруппы: флаг (без страны — глобус), сервер, «:порт · состояние · приложения» и пинг
    справа (full) или «:порт · N приложений»."""
    srv = ctrl.store.catalog.resolve(g)
    cc, name = split_flag(srv.name if srv else g.name)
    rules = ctrl.store.rules.of(g)
    if full:
        ping, tone = ping_text(ctrl.pings.ms.get(srv.id, False) if srv else False)
        detail = (f":{g.port}", row_status(ctrl, g)[0], ", ".join(rule_title(r) for r in rules))
    else:
        ping, tone, detail = "", "", (f":{g.port}", apps_text(len(rules)))
    return {"text": plain(name or g.name), "flag": cc, "icon": "" if cc else "globe",
            "detail": plain(" · ".join(x for x in detail if x)), "right": ping, "right_tone": tone}


def group_entry(ctrl: Controller, g: Group, apps: bool) -> dict:
    """Поля пункта обычной группы: точка состояния, имя, «рабочий сервер · :порт[ · N приложений]»."""
    srv = ctrl.store.catalog.resolve(g)
    detail = (split_flag(srv.name)[1] if srv else T.status.empty, f":{g.port}" if g.port else "",
              apps_text(len(ctrl.store.rules.of(g))) if apps else "")
    return {"text": plain(group_title(g)), "dot": GREEN if ctrl.ports.group_up(g) else GREY,
            "detail": plain(" · ".join(x for x in detail if x))}


def undo_auto(win: MainWindow, text: str, change: AutoChange) -> None:
    """Тост переноса или смены сервера с «Вернуть»."""
    win.toast(plain(text), GREEN, (T.section.revert, lambda: _on_undo_auto(win, change)))


def _on_undo_auto(win: MainWindow, change: AutoChange) -> None:
    revert_auto(win, change)


def revert_auto(win: MainWindow, change: AutoChange) -> None:
    """`Autos.revert`; прежний порт удалённой автогруппы занят — она вернулась с новым: тост об этом."""
    if moved := win.ctrl.autos.revert(change):
        win.toast("; ".join(T.groups.port_taken.format(old=old, name=group_title(g), port=g.port)
                            for g, old in moved), YELLOW)


def promoted(win: MainWindow, g: Group, old_port: int) -> None:
    """Тост «автогруппа стала группой» с отменой (`demote`)."""
    win.toast(T.groups.promoted.format(name=group_title(g), port=g.port), GREEN,
              (T.groups.undo, lambda: _on_demote(win, g.id, old_port)))


def _on_demote(win: MainWindow, group_id: str, port: int) -> None:
    win.ctrl.autos.demote(group_id, port)
