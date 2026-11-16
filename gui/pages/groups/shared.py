"""Общее для карточек, меню групп и списка серверов: адрес порта, поля приложений, пункты групп в меню, тосты
с отменой."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from app.actions.apps import MoveChange
from app.actions.groups import FreeChange
from app.state.models import OTHERS, Group, Rule
from gui.kit.menu import Item, MenuItem
from common.texts import T
from gui.kit.theme import GREEN, GREY, YELLOW, app_hue, plain, split_flag
from gui.present import apps_text, exe_name, group_title, rule_title

if TYPE_CHECKING:
    from app.controller import Controller
    from gui.window import MainWindow

_LOOPBACK = "127.0.0.1"  # адрес порта в меню и при копировании: с этой машины, даже когда порт слушает 0.0.0.0
_APPS_MAX = 12  # приложений в раскрытой группе


def address(g: Group) -> str:
    return f"{_LOOPBACK}:{g.port}" if g.port else T.groups.no_port


def _chip(r: Rule, name: str, hint: list[str], checked: bool) -> dict:
    off = [T.groups.app_disabled] * (not r.enabled)
    return {"key": r.id, "name": name, "letter": "*" if r.id == OTHERS else name[:1].upper(),
            "hue": app_hue(name), "checked": checked, "count": "", "exe": "", "stay": "", "off": not r.enabled,
            "hint": "\n".join(off + hint)}


def _chips(r: Rule, checked: bool, unfolded: bool) -> list[dict]:
    """Чипы правила; «Все остальные» — со звёздочкой, как на странице «Правила». Правило нескольких exe свёрнуто —
    один чип: имя правила (без имени — первый exe), число exe (count) и их список в подсказке; развёрнуто — чип
    на каждый exe (exe — тянется только он, stay — сколько останется в правиле). Выключенное правило — серое (off), в подсказке — что оно выключено."""
    exes = [exe_name(p) for p in r.processes]
    if len(exes) < 2:
        return [_chip(r, rule_title(r), [], checked)]
    if not unfolded:
        return [_chip(r, r.name or exes[0], [", ".join(exes)], checked) | {"count": str(len(exes))}]
    stay = T.groups.drop_stay.format(n=len(exes) - 1)
    return [_chip(r, exe, [r.name] * bool(r.name), checked) | {"exe": p, "stay": stay}
            for p, exe in zip(r.processes, exes)]


def apps_row(g: Group, rules: list[Rule], picked: set[str] | None, expanded: bool) -> dict:
    """Поля приложений карточки: свёрнуто — первые два чипа (правила нескольких exe свёрнуты) и «ещё N», раскрыто —
    чип на каждый exe сеткой, не больше _APPS_MAX, остальные — на странице «Правила» (rest), в режиме выбора — все.
    gone — имя группы с auto_port, которая удалится, если унести её единственное правило; drop — плашка цели
    перетаскивания: «→ группа», за ним drop_port."""
    folded = [c for r in rules for c in _chips(r, r.id in (picked or ()), False)]
    apps = [c for r in rules for c in _chips(r, r.id in (picked or ()), True)]
    cut = picked is None and len(apps) > _APPS_MAX
    return {"chips": folded[:2], "apps": apps[:_APPS_MAX] if cut else apps,
            "more": T.groups.more.format(n=len(folded) - 2) if len(folded) > 2 else "",
            "rest": T.groups.apps_all.format(n=len(apps)) if cut else "", "expanded": expanded or picked is not None,
            "gone": group_title(g) if g.auto_port and len(rules) == 1 else "",
            "drop": T.groups.drop_to.format(server=group_title(g)), "drop_port": f":{g.port}" if g.port else ""}


def group_entry(ctrl: Controller, g: Group) -> dict:
    """Поля пункта группы: точка состояния, имя, «рабочий сервер · :порт · N приложений»."""
    srv = ctrl.store.catalog.resolve(g)
    detail = (split_flag(srv.name)[1] if srv else T.status.empty, f":{g.port}" if g.port else "",
              apps_text(len(ctrl.store.rules.of(g))))
    return {"text": plain(group_title(g)), "dot": GREEN if ctrl.ports.group_up(g) else GREY,
            "detail": plain(" · ".join(x for x in detail if x))}


def group_items(ctrl: Controller, skip: str, on_pick: Callable[[Group], None], query: str = "") -> list[MenuItem]:
    """Группы, кроме skip, подходящие под query."""
    q = query.strip().lower()
    return [Item(**group_entry(ctrl, g), action=lambda g=g: on_pick(g))
            for g in ctrl.store.groups if g.id != skip and q in group_title(g).lower()]


def _on_undo_free(win: MainWindow, change: FreeChange) -> None:
    win.ctrl.groups.revert_free(change)


def undo_free(win: MainWindow, change: FreeChange) -> None:
    """Тост замены свободного сервера с «Вернуть»."""
    old, new = (plain(split_flag(n)[1] or n) for n in (change.old_name, change.new_name))
    win.toast(T.section.free_changed.format(old=old, new=new), GREEN,
              (T.section.revert, lambda: _on_undo_free(win, change)))


def _on_undo_move(win: MainWindow, change: MoveChange) -> None:
    """`Apps.revert`; прежний порт удалённой группы занят — она вернулась с новым: тост об этом."""
    if moved := win.ctrl.apps.revert(change):
        win.toast("; ".join(T.groups.port_taken.format(old=old, name=group_title(g), port=g.port)
                            for g, old in moved), YELLOW)


def undo_move(win: MainWindow, text: str, change: MoveChange) -> None:
    """Тост переноса или удаления приложения с «Вернуть»."""
    win.toast(plain(text), GREEN, (T.section.revert, lambda: _on_undo_move(win, change)))
