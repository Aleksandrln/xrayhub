"""Общее для карточек групп и строк автогрупп: адрес порта, состояние, поля строк и приложений, пункты меню, тосты
с отменой."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from app.actions.autos import AutoChange
from app.actions.groups import FreeChange
from app.state.models import OTHERS, Group, Rule
from gui.kit.menu import Item, Label, MenuHead, MenuItem
from common.texts import T
from gui.kit.theme import ACCENT, GREEN, GREY, RED, YELLOW, app_hue, ping_text, plain, split_flag
from gui.present import apps_text, exe_name, group_status, group_title, rule_target, rule_title

if TYPE_CHECKING:
    from app.controller import Controller
    from gui.window import MainWindow

LOOPBACK = "127.0.0.1"  # адрес порта в меню и при копировании: с этой машины, даже когда порт слушает 0.0.0.0
_APPS_MAX = 12  # приложений в раскрытой группе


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


def chip_apps(r: Rule) -> str:
    """exe правила через запятую."""
    return ", ".join(exe_name(p) for p in r.processes)


def _chip(r: Rule, checked: bool) -> dict:
    """Чип приложения; «Все остальные» — со звёздочкой, как на странице «Правила». У правила нескольких exe — их
    число (count) и список (hint, подсказка чипа)."""
    title = rule_title(r)
    many = len(r.processes) > 1
    return {"key": r.id, "name": title, "letter": "*" if r.id == OTHERS else title[:1].upper(), "hue": app_hue(title),
            "checked": checked, "count": str(len(r.processes)) if many else "", "hint": chip_apps(r) if many else ""}


def apps_row(g: Group, rules: list[Rule], picked: set[str] | None, expanded: bool, target: str) -> dict:
    """Поля приложений карточки и строки автогруппы: свёрнуто — первые два чипа и «ещё N», раскрыто — сеткой не
    больше _APPS_MAX, остальные — на странице «Правила» (rest), в режиме выбора — все. gone — имя автогруппы, которая опустеет, если унести её единственное приложение;
    drop — плашка цели перетаскивания: «→ target», за ним drop_port."""
    apps = [_chip(r, r.id in (picked or ())) for r in rules]
    cut = picked is None and len(apps) > _APPS_MAX
    return {"chips": apps[:2], "apps": apps[:_APPS_MAX] if cut else apps,
            "more": T.groups.more.format(n=len(apps) - 2) if len(apps) > 2 else "",
            "rest": T.groups.apps_all.format(n=len(apps)) if cut else "", "expanded": expanded or picked is not None, "gone": group_title(g) if g.auto and len(apps) == 1 else "",
            "drop": T.groups.drop_to.format(server=target), "drop_port": f":{g.port}" if g.port else ""}


def menu_head(ctrl: Controller, g: Group, *parts: str, on_delete: Callable[[], None] | None = None) -> MenuHead:
    """Шапка меню: имя, состояние как на карточке, адрес порта и parts; on_delete — корзина."""
    status, tone = row_status(ctrl, g)
    return MenuHead(group_title(g), status, tone, " · ".join(x for x in (address(g), *parts) if x), on_delete,
                    T.groups.menu_delete)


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


def _auto_entry(ctrl: Controller, g: Group) -> dict:
    """Поля пункта автогруппы: флаг (без страны — глобус), сервер, «:порт · состояние · приложения», пинг справа."""
    srv = ctrl.store.catalog.resolve(g)
    cc, name = split_flag(srv.name if srv else g.name)
    ping, tone = ping_text(ctrl.pings.ms.get(srv.id, False) if srv else False)
    detail = (f":{g.port}", row_status(ctrl, g)[0], ", ".join(rule_title(r) for r in ctrl.store.rules.of(g)))
    return {"text": plain(name or g.name), "flag": cc, "icon": "" if cc else "globe",
            "detail": plain(" · ".join(x for x in detail if x)), "right": ping, "right_tone": tone}


def _group_entry(ctrl: Controller, g: Group) -> dict:
    """Поля пункта обычной группы: точка состояния, имя, «рабочий сервер · :порт · N приложений»."""
    srv = ctrl.store.catalog.resolve(g)
    detail = (split_flag(srv.name)[1] if srv else T.status.empty, f":{g.port}" if g.port else "",
              apps_text(len(ctrl.store.rules.of(g))))
    return {"text": plain(group_title(g)), "dot": GREEN if ctrl.ports.group_up(g) else GREY,
            "detail": plain(" · ".join(x for x in detail if x))}


def group_items(ctrl: Controller, skip: str, on_pick: Callable[[Group], None], query: str = "") -> list[MenuItem]:
    """Группы, кроме skip, подходящие под query: обычные, затем «ВРЕМЕННЫЕ» (автогруппы) с пингом
    и приложениями."""
    q = query.strip().lower()
    fits = [g for g in ctrl.store.groups if g.id != skip and q in group_title(g).lower()]
    manual = [Item(**_group_entry(ctrl, g), action=lambda g=g: on_pick(g)) for g in fits if not g.auto]
    auto = [Item(**_auto_entry(ctrl, g), action=lambda g=g: on_pick(g)) for g in fits if g.auto]
    return manual + (["-"] if manual and auto else []) + ([Label(T.groups.list_temp)] if auto else []) + auto


def bind_app(win: MainWindow, group_id: str, exe: str, path: str = "") -> None:
    """exe — в группу (`Rules.add_app`); правило у приложения уже было — тост «exe: было → группа»."""
    ctrl = win.ctrl
    old = ctrl.store.rules.for_app(exe)
    before = rule_target(ctrl, old)["target"] if old else ""
    if (rule := ctrl.rules.add_app(group_id, exe, path)) and old:
        new = rule_target(ctrl, rule)["target"]
        win.toast(plain(T.groups.app_moved.format(app=exe, old=before, new=new)), GREEN)


def _on_undo_free(win: MainWindow, change: FreeChange) -> None:
    win.ctrl.groups.revert_free(change)


def undo_free(win: MainWindow, change: FreeChange) -> None:
    """Тост замены свободного сервера с «Вернуть»."""
    old, new = (plain(split_flag(n)[1] or n) for n in (change.old_name, change.new_name))
    win.toast(T.section.free_changed.format(old=old, new=new), GREEN,
              (T.section.revert, lambda: _on_undo_free(win, change)))


def revert_auto(win: MainWindow, change: AutoChange) -> None:
    """`Autos.revert`; прежний порт удалённой автогруппы занят — она вернулась с новым: тост об этом."""
    if moved := win.ctrl.autos.revert(change):
        win.toast("; ".join(T.groups.port_taken.format(old=old, name=group_title(g), port=g.port)
                            for g, old in moved), YELLOW)


def _on_undo_auto(win: MainWindow, change: AutoChange) -> None:
    revert_auto(win, change)


def undo_auto(win: MainWindow, text: str, change: AutoChange) -> None:
    """Тост переноса или смены сервера с «Вернуть»."""
    win.toast(plain(text), GREEN, (T.section.revert, lambda: _on_undo_auto(win, change)))


def _on_demote(win: MainWindow, group_id: str, port: int) -> None:
    win.ctrl.autos.demote(group_id, port)


def promoted(win: MainWindow, g: Group, old_port: int) -> None:
    """Тост «автогруппа стала группой» с отменой (`demote`)."""
    win.toast(T.groups.promoted.format(name=group_title(g), port=g.port), GREEN,
              (T.groups.undo, lambda: _on_demote(win, g.id, old_port)))
