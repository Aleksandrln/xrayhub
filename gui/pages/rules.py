"""Страницы «Правила» (приложения, «Все остальные» над списком) и «Адреса и сети» (пронумерованы в порядке проверки).
Цель — группа, сервер (группа только его), напрямую, блок. На «Правилах»: «Если прокси не работает» — общее
для правил; маршрутизация через sing-box — переключатель, статус; рамка — другие перехватчики трафика
(Tun.conflicts): как настроить их вместе с XrayHub. Поиск у каждой страницы свой; фильтр — правила одной группы
на обеих."""
from __future__ import annotations

from typing import TYPE_CHECKING

from app.services.tun import PROXIFIER
from app.state.models import GROUP, OTHERS, Group, Rule
from app.state.rules import is_site, same_flags
from common.parser.models import Server
from gui.kit.menu import Item, MenuHead, MenuItem
from common.texts import T
from gui.kit.theme import app_hue, fmt_speed
from gui.kit.ui import Rows
from gui.rows import rule_choice
from gui.present import exe_name, group_title, host_text, rule_conditions, rule_speeds, rule_target, rule_title, \
    tun_status
from .groups.shared import on_group_on, set_rule_enabled, warn_group_off

if TYPE_CHECKING:
    from app.state.store import Store
    from gui.window import MainWindow

_GONE = "gone"  # цель — удалённая группа
_MARKS = {"# ": "head", "+ ": "ok", "- ": "bad"}  # начало строки T.conflict → NoteLine.kind


def _short(items: list) -> str:
    return ", ".join(map(str, items))


def _note(text: str) -> list[dict]:
    """Текст T.conflict → строки рамки (NoteLine)."""
    return [{"kind": _MARKS[s[:2]], "text": s[2:]} if s[:2] in _MARKS else {"kind": "text", "text": s}
            for s in text.splitlines() if s]


def _via(r: Rule) -> str:
    """Где действует правило адресов и сетей."""
    return T.rules.via_both if r.via_tun and r.via_ports else T.rules.via_ports if r.via_ports else T.rules.via_tun


def _fits(r: Rule, query: str) -> bool:
    """Поиск: имя правила, приложения, хосты, адреса, порты."""
    return any(query in str(x).lower() for x in (rule_title(r), *r.processes, *map(host_text, r.domains), *r.ip_cidr,
                                                 *r.ports))


def _mismatch(rule: Rule, other: Rule) -> str:
    """Почему правило other с той же целью не объединить с rule."""
    state = "" if other.enabled == rule.enabled else T.rules.merge_on if other.enabled else T.rules.merge_off
    return ", ".join(x for x in (state, "" if same_flags(rule, other) else T.rules.merge_flags) if x)


def _target_key(store: Store, r: Rule) -> str:
    """Цель правила: «g:id группы», _GONE, DIRECT или BLOCK."""
    if r.action != GROUP:
        return r.action
    return f"g:{r.group_id}" if store.groups.get(r.group_id) else _GONE


class RulesPage:
    def __init__(self, win: "MainWindow") -> None:
        self._win = win
        self._apps, self._sites = Rows(), Rows()
        self._group = ""  # фильтр: id группы, "" — все правила
        self._near: dict[str, tuple[str, str]] = {}  # id правила → соседи в показанном списке (выше, ниже), "" — нет
        self._note = Rows()  # строки рамки о других перехватчиках
        g = win.ui.Rules
        g.apps, g.sites = self._apps, self._sites
        g.conflict_lines = self._note
        g.conflict_open = True
        win.bind(g, add=self._on_add, routing_changed=win.on_set_routing, open=self._on_open, menu=self._on_menu,
                 toggle=self._on_toggle, route=self._on_route, clear_filter=self._on_clear_filter,
                 search_edited=self._on_search, fallback_changed=self._on_fallback,
                 conflict_fold=self._on_conflict_fold)

    def show_group(self, group_id: str) -> None:
        """Только правила группы group_id; "" — все."""
        self._group = group_id
        self.refresh()

    def refresh(self) -> None:
        """Состояние sing-box, куда сейчас идёт трафик каждого приложения и его скорость. Страница не на экране —
        ничего: её обновит показ (MainWindow._show_page)."""
        if not (self._win.on_screen("rules") or self._win.on_screen("sites")):
            return
        ctrl, g = self._win.ctrl, self._win.ui.Rules
        g.routing = ctrl.store.settings.routing_enabled
        g.status, g.status_tone, g.status_hint = tun_status(ctrl)
        g.fallback = ctrl.store.settings.on_port_down
        self._show_conflicts(ctrl.tun.conflicts if g.routing else [])
        group = ctrl.store.groups.get(self._group) if self._group else None
        self._group = group.id if group else ""
        g.filter = T.rules.filter.format(name=group_title(group)) if group else ""
        mine = [r for r in ctrl.store.rules if not group or r.action == GROUP and r.group_id == group.id]
        down = rule_speeds(ctrl)
        g.others = self._rule_row(ctrl.store.rules.others, down)
        number = {r.id: i for i, r in enumerate(ctrl.store.rules.sites, 1)}
        self._near = {}
        for site, model, query, field in ((False, self._apps, g.search, "apps_empty"),
                                          (True, self._sites, g.sites_search, "sites_empty")):
            q = query.strip().lower()
            part = [r for r in mine if is_site(r) == site and (not q or _fits(r, q))]
            ids = [r.id for r in part]
            self._near |= {i: (above, below) for above, i, below in zip(["", *ids], ids, [*ids[1:], ""])}
            model.show([self._rule_row(r, down, number.get(r.id, 0)) for r in part])
            empty = T.common.not_found if q else T.rules.filter_empty if group else T.rules.empty
            setattr(g, field, "" if part else empty)

    def _show_conflicts(self, found: list[str]) -> None:
        """Рамка о других перехватчиках: Proxifier и программы со своим TUN настраиваются по-разному."""
        tun = ", ".join(c for c in found if c != PROXIFIER)
        parts = [T.conflict.proxifier if PROXIFIER in found else "", T.conflict.tun.format(names=tun) if tun else ""]
        self._win.ui.Rules.conflict = T.conflict.title.format(names=", ".join(found)) if found else ""
        self._note.show(_note("\n".join(parts)))

    def _rule_row(self, r: Rule, down: dict[str, float], number: int = 0) -> dict:
        """number — место правила адресов и сетей в порядке проверки (на квадрате вместо буквы)."""
        t = rule_target(self._win.ctrl, r)
        title = rule_title(r)
        if number:
            path = " · ".join(x for x in (rule_conditions(r) if r.name else "", _via(r)) if x)
        else:  # пути и имена exe — если заголовок не они сами
            path = _short(r.processes) if r.name or any(exe_name(p) != p for p in r.processes) else ""
        store = self._win.ctrl.store
        letter = str(number) if number else title[:1].upper()
        return t | {"id": r.id, "key": _target_key(store, r), "letter": letter, "hue": app_hue(title),
                    "title": title, "path": path, "enabled": r.enabled,
                    "active": store.rule_on(r), "children": r.children, "over_parent": not r.obey,
                    "traffic": T.units.received.format(size=fmt_speed(down[r.id])) if r.id in down else ""}

    # --- обработчики ---

    def _on_clear_filter(self) -> None:
        self.show_group("")

    def _on_search(self, _text: str) -> None:
        self.refresh()

    def _on_conflict_fold(self) -> None:
        g = self._win.ui.Rules
        g.conflict_open = not g.conflict_open

    def _on_fallback(self, action: str) -> None:
        self._win.ctrl.rules.set_on_port_down(action)

    def _on_open(self, rule_id: str) -> None:
        if rule := self._win.ctrl.store.rules.get(rule_id):
            self._win.dialogs.rule(self._on_save, rule)

    def _on_toggle(self, rule_id: str, on: bool) -> None:
        set_rule_enabled(self._win, rule_id, on)

    def _on_route(self, rule_id: str) -> None:
        if rule := self._win.ctrl.store.rules.get(rule_id):
            title = T.target.title_others if rule.id == OTHERS else T.target.title.format(app=rule_title(rule))
            self._win.dialogs.target(title, rule_choice(rule), lambda gid: self._on_route_group(rule_id, gid),
                                     lambda s: self._on_route_server(rule_id, s),
                                     lambda a: self._on_route_action(rule_id, a))

    def _on_pick_server(self, g: Group) -> None:
        self._win.dialogs.free_server(g, lambda s: on_group_on(self._win, g.id, s))

    def _on_route_group(self, rule_id: str, group_id: str) -> None:
        self._win.ctrl.rules.route_to_group(rule_id, group_id)
        warn_group_off(self._win, rule_id)

    def _on_route_server(self, rule_id: str, server: Server) -> None:
        self._win.ctrl.apps.move_to_server({rule_id: []}, server)
        warn_group_off(self._win, rule_id)

    def _on_route_action(self, rule_id: str, action: str) -> None:
        self._win.ctrl.rules.route_direct(rule_id, action)

    def _on_add(self, kind: str) -> None:
        """kind — site или app."""
        self._win.dialogs.rule(self._on_save, site=kind == "site")

    def _on_save(self, rule: Rule) -> None:
        self._win.ctrl.rules.save(rule)
        warn_group_off(self._win, rule.id)

    def _on_duplicate(self, rule_id: str) -> None:
        self._win.ctrl.rules.duplicate(rule_id)

    def _on_delete(self, rule: Rule) -> None:
        self._win.confirm(T.rules.delete_title, T.rules.delete_ask.format(name=rule_title(rule)),
                          lambda: self._on_delete_confirmed(rule.id))

    def _on_delete_confirmed(self, rule_id: str) -> None:
        self._win.ctrl.rules.remove(rule_id)

    def _on_move(self, rule_id: str, other_id: str) -> None:
        self._win.ctrl.rules.move_past(rule_id, other_id)

    def _on_merge(self, rule_id: str, other_ids: set[str]) -> None:
        self._win.ctrl.rules.merge(rule_id, other_ids)

    def _on_split(self, rule_id: str) -> None:
        self._win.ctrl.rules.split(rule_id)

    def _merge_items(self, rule_id: str) -> list[MenuItem]:
        """«Сгруппировать с ›»: правила приложений с той же целью. Подходящие (RuleList.mergeable), при нескольких —
        сначала все; ниже — серые, справа — что не совпало."""
        rules = self._win.ctrl.store.rules
        rule, fit = rules.get(rule_id), rules.mergeable(rule_id)
        each = [Item(rule_title(r), lambda r=r: self._on_merge(rule_id, {r.id}),
                     hint=str(len(r.processes)) if len(r.processes) > 1 else "") for r in fit]
        if len(fit) > 1:
            each[:0] = [Item(T.rules.merge_all.format(n=len(fit)),
                             lambda: self._on_merge(rule_id, {r.id for r in fit})), "-"]
        rest = [Item(rule_title(r), lambda r=r: self._on_merge(rule_id, {r.id}), hint=_mismatch(rule, r), disabled=True)
                for r in rules.same_target(rule_id) if r not in fit]
        return [*each, *(["-"] if each and rest else []), *rest]

    def _group_item(self, rule: Rule) -> Item | None:
        """Как запустить группу правила: пустой — выбрать сервер, выключенной — включить; серый пункт — рабочего
        сервера нет, Groups.power её не включит."""
        store = self._win.ctrl.store
        g = store.groups.get(rule.group_id) if rule.action == GROUP else None
        if not g:
            return None
        if not g.refs:
            return Item(T.rules.group_pick, lambda: self._on_pick_server(g), "server", panel=True)
        if g.enabled:
            return None
        ready = store.catalog.resolve(g) is not None
        return Item(T.rules.group_on, lambda: on_group_on(self._win, g.id), "power",
                    "" if ready else T.status.server_missing, disabled=not ready)

    def _on_menu(self, rule_id: str) -> None:
        """«···» и правый клик по строке правила. Шапка — куда идёт трафик, удаление — корзина в ней. «Выше» и «Ниже» —
        мимо соседа в списке (скрытые поиском остаются на месте); группа не работает — _group_item; у правила адресов
        и сетей ещё «Дублировать», у правила приложений — «Сгруппировать с» и «Разгруппировать»."""
        if not (rule := self._win.ctrl.store.rules.get(rule_id)):
            return
        site = is_site(rule)
        up, down = self._near.get(rule_id, ("", ""))
        merge = self._merge_items(rule_id)
        t = rule_target(self._win.ctrl, rule)
        head = MenuHead(rule_title(rule), "", "", " · ".join(x for x in (t["target"], t["detail"]) if x),
                        lambda: self._on_delete(rule), T.rules.delete_title)
        self._win.menu([
            Item(T.common.edit, lambda: self._on_open(rule_id), "pencil"),
            self._group_item(rule),
            site and Item(T.rules.menu_duplicate, lambda: self._on_duplicate(rule_id), "copy"),
            bool(merge) and Item(T.rules.menu_merge, merge, "merge"),
            len(rule.processes) > 1 and Item(T.rules.menu_split, lambda: self._on_split(rule_id), "split",
                                             str(len(rule.processes))),
            up and Item(T.common.up, lambda: self._on_move(rule_id, up), "up"),
            down and Item(T.common.down, lambda: self._on_move(rule_id, down), "down"),
        ], head=head)
