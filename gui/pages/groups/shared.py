"""Общее для карточек, меню групп, списка серверов и правил: адрес порта, поля приложений, пункты групп в меню,
тосты с отменой, переключатель правила."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING
from urllib.parse import quote

from app.actions.apps import MoveChange
from app.actions.groups import FreeChange
from app.state.models import OTHERS, Group, Rule
from app.state.rules import app_key, is_place
from common import loopback
from common.parser.models import Server
from gui.kit.menu import Item, MenuItem
from common.texts import T
from gui.kit.theme import GREEN, YELLOW, app_hue, plain, plain_name
from gui.present import apps_text, exe_name, group_title, rule_title
from gui.rows import group_entry

if TYPE_CHECKING:
    from app.controller import Controller
    from app.state.store import Store
    from gui.window import MainWindow

_APPS_MAX = 12  # приложений в раскрытой группе
_TAKEN_MAX = 3  # имён в тосте о приложениях из другого правила, больше — их число


def address(g: Group) -> str:
    """Адрес порта в меню и при копировании: 127.0.0.1 — с этой машины, даже когда порт слушает 0.0.0.0;
    пусто — порта нет."""
    return loopback.addr(g.port) if g.port else ""


def proxy_url(ctrl: Controller, g: Group, scheme: str) -> str:
    """Адрес порта группы для копирования: с логином и паролем, если пароль портов задан."""
    auth = ctrl.store.settings.port_auth
    login = ":".join(quote(x, safe="") for x in auth) + "@" if auth else ""
    return f"{scheme}://{login}{address(g)}"


def _chip(r: Rule, name: str, hint: list[str], checked: bool) -> dict:
    return {"key": r.id, "name": name, "letter": "*" if r.id == OTHERS else name[:1].upper(),
            "hue": app_hue(name), "checked": checked, "count": "", "exe": "", "stay": "", "off": not r.enabled,
            "hint": "\n".join(hint)}


def _place(process: str) -> str:
    """В подсказке чипа: exe — имя, папка — весь путь: одноимённых бывает несколько."""
    return process if is_place(process) else exe_name(process)


def _rule_chip(r: Rule, checked: bool, fate: str = "") -> dict:
    """Чип правила: «Все остальные» — со звёздочкой, как на странице «Правила»; у правила нескольких exe — имя
    правила (без имени — первый exe), число exe (count) и их список в подсказке. Выключенное правило — серое (off),
    в подсказке — куда идёт его трафик (fate, present.off_fate; "" — без неё). Свёрнутая группа — такие чипы,
    в раскрытой — правило целиком у кусков подложки его exe. У папки в подсказке — путь."""
    off = [T.groups.app_disabled.format(fate=fate)] * bool(fate and not r.enabled)
    if len(r.processes) < 2:
        return _chip(r, rule_title(r), off + [p for p in r.processes if is_place(p)], checked)
    name = r.name or exe_name(r.processes[0])
    return _chip(r, name, [*off, ", ".join(map(_place, r.processes))], checked) | {"count": str(len(r.processes))}


def rule_picks(r: Rule) -> set[tuple[str, str]]:
    """Отметки режима выбора у правила: (id, exe) на каждый exe; у «Все остальные» — (id, "")."""
    return {(r.id, p) for p in r.processes or [""]}


def _exe_chips(r: Rule, picked: set[tuple[str, str]]) -> list[dict]:
    """Чипы exe правила в раскрытой группе, подсказка — только путь папки (куда идёт трафик выключенного — note
    подложки): exe — перетаскивается и отмечается только он, stay — сколько exe останется в правиле."""
    stay = T.groups.drop_stay.format(n=len(r.processes) - 1)
    return [_chip(r, exe_name(p), [p] if is_place(p) else [], (r.id, p) in picked) | {"exe": p, "stay": stay}
            for p in r.processes]


def _size(r: Rule) -> int:
    """Чипов exe правила в раскрытой группе; у «Все остальные» — один."""
    return max(1, len(r.processes))


def _fitting(rules: list[Rule], limit: int) -> list[Rule]:
    """Правила раскрытой группы: нескольких exe — первыми, не больше limit чипов; правило — целиком, первое — всегда."""
    out, n = [], 0
    for r in sorted(rules, key=lambda r: len(r.processes) < 2):
        n += _size(r)
        if out and n > limit:
            break
        out.append(r)
    return out


def _flow(head: dict, apps: list[dict], note: str) -> list[dict]:
    """Правило в потоке apps_row: head — его чип, apps — чипы exe правила нескольких exe (у остальных пусто)."""
    if not apps:
        return [{"app": head, "head": head, "framed": False, "first": True, "last": True, "note": ""}]
    head = head | {"hint": ""}
    return [{"app": a, "head": head, "framed": True, "first": i == 0, "last": i == len(apps) - 1, "note": note}
            for i, a in enumerate(apps)]


def apps_row(g: Group, rules: list[Rule], picked: set[tuple[str, str]] | None, expanded: bool,
             fate: str = "") -> dict:
    """Поля приложений карточки: свёрнуто — первые два чипа правил и «ещё N»; раскрыто — один поток (flow): правила
    нескольких exe — чип на каждый exe на кусках общей подложки (head — чип правила без подсказки, first/last —
    края подложки, у last note — куда идёт трафик выключенного), за ними остальные. Раскрыто не больше _APPS_MAX
    чипов exe, по правилам целиком, остальные — на странице «Правила» (rest), в режиме выбора (picked —
    отметки, rule_picks) — все. fate — куда идёт трафик выключенных правил (present.off_fate); у выключенной группы
    все чипы серые, fate не показывается. gone — имя группы с auto_port, которая удалится, если унести её
    единственное правило; drop — плашка цели перетаскивания: «→ группа», за ним drop_port."""
    fate, dim = (fate, {}) if g.enabled else ("", {"off": True})
    marks = picked or set()
    heads = {r.id: _rule_chip(r, rule_picks(r) <= marks, fate) | dim for r in rules}
    total = sum(map(_size, rules))
    cut = picked is None and total > _APPS_MAX
    flow = []
    for r in _fitting(rules, _APPS_MAX if cut else total):
        apps = [a | dim for a in _exe_chips(r, marks)] if len(r.processes) > 1 else []
        flow += _flow(heads[r.id], apps, T.groups.rule_off.format(fate=fate) if fate and not r.enabled else "")
    return {"chips": list(heads.values())[:2],
            "more": T.groups.more.format(n=len(rules) - 2) if len(rules) > 2 else "", "flow": flow,
            "rest": T.groups.apps_all.format(n=total) if cut else "", "expanded": expanded or picked is not None,
            "gone": group_title(g) if g.auto_port and len(rules) == 1 else "",
            "drop": T.groups.drop_to.format(server=group_title(g)), "drop_port": f":{g.port}" if g.port else ""}


def group_items(ctrl: Controller, skip: str, on_pick: Callable[[Group], None], query: str = "") -> list[MenuItem]:
    """Группы, кроме skip, подходящие под query."""
    q = query.strip().lower()
    return [Item(**group_entry(ctrl, g), action=lambda g=g: on_pick(g))
            for g in ctrl.store.groups if g.id != skip and q in group_title(g).lower()]


def pin_items(ctrl: Controller, server: Server, on_pin: Callable[[Group], None], on_new: Callable[[], None],
              skip: Group | None = None) -> list[MenuItem]:
    """Сервер в группу (стрелка строки сервера — в свободный слот, «Копировать в группу ›» карточки — в закреплённые):
    группы, кроме skip, — первой выбранная (с контуром, как её карточка), затем включённые, выключенные (закрепление
    не включает); «Новая группа»; в конце — заблокированные со значком замка (рабочий у них не меняется,
    Groups.to_free и add_pinned), затем серыми те, где сервер уже есть (закреплён или свободный). Выбранная первой и
    такой — серой или с замком."""
    items = []
    for g in ctrl.store.groups:
        if g is skip:
            continue
        entry = group_entry(ctrl, g) | {"selected": g.id == ctrl.store.selected}
        if ctrl.store.catalog.ref_of(g, server):
            rank, entry = 3, entry | {"hint": T.groups.copy_has}
        else:
            rank = 2 if g.locked else 0 if g.enabled else 1
            if g.locked:
                entry |= {"dot": "", "icon": "lock"}
        items.append((rank, Item(**entry, action=lambda g=g: on_pin(g), disabled=rank == 3)))
    items.sort(key=lambda r: (not r[1].selected, r[0]))
    first = [item for _, item in items[:1] if item.selected]
    rest = items[len(first):]
    return [*first, "-", *(item for rank, item in rest if rank < 2), "-", Item(T.section.new_group, on_new, "plus"),
            "-", *(item for rank, item in rest if rank > 1)]


def _on_undo_free(win: MainWindow, change: FreeChange) -> None:
    win.ctrl.groups.revert_free(change)


def undo_free(win: MainWindow, change: FreeChange) -> None:
    """Тост замены свободного сервера с «Вернуть». Прежний не отвечал — вместо него сообщение о нём: возвращает
    оттуда."""
    if win.offers_back(change.group_id, change.working):
        return
    old, new = map(plain_name, (change.old_name, change.new_name))
    win.toast(T.section.free_changed.format(old=old, new=new), GREEN,
              (T.section.revert, lambda: _on_undo_free(win, change)))


def _on_undo_move(win: MainWindow, change: MoveChange) -> None:
    """`Apps.revert`; прежний порт удалённой группы занят — она вернулась с новым: тост об этом."""
    if moved := win.ctrl.apps.revert(change):
        win.toast("; ".join(T.groups.port_taken.format(old=old, name=group_title(g), port=g.port)
                            for g, old in moved), YELLOW)


def undo_move(win: MainWindow, text: str, change: MoveChange) -> None:
    """Тост переноса, удаления приложения или сохранения правила с «Вернуть»."""
    win.toast(plain(text), GREEN, (T.section.revert, lambda: _on_undo_move(win, change)))


def open_port(win: MainWindow, group_id: str) -> None:
    """«Локальный прокси» в карточке, «Включить локальный прокси» в меню."""
    if port := win.ctrl.groups.open_port(group_id):
        win.toast(T.groups.port_opened.format(port=port), GREEN)


def _on_undo_port(win: MainWindow, group_id: str, port: int) -> None:
    if error := win.ctrl.groups.revert_port(group_id, port):
        win.toast(error, YELLOW)


def release_port(win: MainWindow, g: Group) -> None:
    """«Освободить порт» в меню: тост с «Вернуть»."""
    if port := win.ctrl.groups.release_port(g.id):
        win.toast(T.groups.port_released.format(port=port), GREEN,
                  (T.section.revert, lambda: _on_undo_port(win, g.id, port)))


def on_group_on(win: MainWindow, group_id: str, server: Server | None = None) -> None:
    """Включить группу; server — сервер пустой группы."""
    if server:
        win.ctrl.groups.to_free(group_id, server)
    win.ctrl.groups.set_enabled(group_id, True)


def _off_group(store: Store, rule_id: str) -> Group | None:
    """Выключенная группа включённого правила: в ней оно не действует (Store.rule_on)."""
    r = store.rules.get(rule_id)
    return store.groups.get(r.group_id) if r and r.enabled and not store.rule_on(r) else None


def warn_group_off(win: MainWindow, *rule_ids: str) -> None:
    """Включённое правило в выключенной группе: тост с «Включить группу». После любой команды, которая включает
    правило или меняет его цель на группу."""
    for rule_id in rule_ids:
        if g := _off_group(win.ctrl.store, rule_id):
            win.toast(T.rules.group_off.format(group=group_title(g)), YELLOW,
                      (T.rules.group_on, lambda: on_group_on(win, g.id)))
            return


def _taken_text(rule: Rule, was: Rule) -> str:
    """Что ушло в rule из прежнего правила was; от него без имени ничего не осталось — «удалено»."""
    ours = {app_key(p) for p in rule.processes}
    taken = [exe_name(p) for p in was.processes if app_key(p) in ours]
    apps = ", ".join(taken) if len(taken) <= _TAKEN_MAX else apps_text(len(taken))
    if len(taken) == len(was.processes) and not was.name:
        return T.rules.taken_gone.format(apps=apps)
    return T.rules.taken.format(apps=apps, rule=rule_title(was))


def save_rule(win: MainWindow, rule: Rule) -> None:
    """Сохранить правило из окна. Приложения ушли в него из других правил — тост об этом с «Вернуть», иначе —
    warn_group_off; тост один, поэтому о выключенной группе в первом — только текст."""
    if not (change := win.ctrl.rules.save(rule)):
        warn_group_off(win, rule.id)
        return
    parts = [_taken_text(rule, was) for _, was in change.claim.losers]
    if g := _off_group(win.ctrl.store, rule.id):
        parts.append(T.rules.group_off.format(group=group_title(g)))
    undo_move(win, " · ".join(parts), change)


def set_rule_enabled(win: MainWindow, rule_id: str, on: bool) -> None:
    """Переключатель правила — только правило (Rules.set_enabled)."""
    win.ctrl.rules.set_enabled(rule_id, on)
    warn_group_off(win, rule_id)
