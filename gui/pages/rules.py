"""Страница «Правила»: «Все остальные» над списком, «Сайты и сети» (нумерованный, в порядке проверки), правила
приложений — списком без рамки. Цель — группа, сервер (группа только
его), напрямую, блок; «Если прокси не работает» — общее для правил; маршрутизация через sing-box — переключатель,
статус. Поиск; фильтр — правила одной группы. Рамка над списком — другие перехватчики трафика (Tun.conflicts): как
настроить их вместе с XrayHub."""
from __future__ import annotations

from typing import TYPE_CHECKING

from app.services.tun import PROXIFIER
from app.state.models import GROUP, Group, Rule
from app.state.rules import is_site
from common.parser.models import Server
from gui.kit.menu import Item, MenuHead, MenuItem
from common.texts import T
from gui.kit.theme import GREY, app_hue, fmt_speed
from gui.kit.ui import Rows
from gui.present import exe_name, group_title, host_text, rule_conditions, rule_speeds, rule_target, rule_title, \
    tun_status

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


def _fits(r: Rule, query: str) -> bool:
    """Поиск: имя правила, приложения, хосты, адреса, порты."""
    return any(query in str(x).lower() for x in (rule_title(r), *r.processes, *map(host_text, r.domains), *r.ip_cidr,
                                                 *r.ports))


def _target_key(store: Store, r: Rule) -> str:
    """Цель правила: «g:id группы», _GONE, DIRECT или BLOCK."""
    if r.action != GROUP:
        return r.action
    return f"g:{r.group_id}" if store.groups.get(r.group_id) else _GONE


def _off_group(store: Store, r: Rule) -> Group | None:
    """Выключенная группа — цель правила: переключатель правила показан выключенным."""
    g = store.groups.get(r.group_id) if r.action == GROUP else None
    return g if g and not g.enabled else None


def _rule_sections(rules: list[Rule]) -> list[tuple[str, bool, list[Rule]]]:
    """Разделы: (ключ, без рамки и заголовка, правила); пустых нет. «Сайты и сети» — карточкой, затем правила
    приложений — списком без рамки."""
    sites, apps = [r for r in rules if is_site(r)], [r for r in rules if not is_site(r)]
    return [(key, plain, part) for key, plain, part in (("sites", False, sites), ("apps", True, apps)) if part]


class RulesPage:
    def __init__(self, win: "MainWindow") -> None:
        self._win = win
        self._rows = Rows()
        self._models: dict[str, Rows] = {}  # ключ раздела → его строки: обновляются на месте
        self._collapsed: set[str] = set()   # свёрнутые разделы, до выхода из приложения
        self._group = ""  # фильтр: id группы, "" — все правила
        self._near: dict[str, tuple[str, str]] = {}  # id правила → соседи в его разделе (выше, ниже), "" — нет
        self._note = Rows()  # строки рамки о других перехватчиках
        g = win.ui.Rules
        g.sections = self._rows
        g.conflict_lines = self._note
        g.conflict_open = True
        win.bind(g, add=self._on_add, routing_changed=win.on_set_routing, open=self._on_open, menu=self._on_menu,
                 toggle=self._on_toggle, route=self._on_route, clear_filter=self._on_clear_filter,
                 search_edited=self._on_search, fold=self._on_fold,
                 fallback_changed=self._on_fallback, conflict_fold=self._on_conflict_fold)

    def show_group(self, group_id: str) -> None:
        """Только правила группы group_id; "" — все."""
        self._group = group_id
        self.refresh()

    def refresh(self) -> None:
        """Состояние sing-box, куда сейчас идёт трафик каждого приложения и его скорость."""
        ctrl, g = self._win.ctrl, self._win.ui.Rules
        g.routing = ctrl.store.settings.routing_enabled
        g.status, g.status_tone = tun_status(ctrl)
        g.fallback = ctrl.store.settings.on_port_down
        found = ctrl.tun.conflicts if g.routing else []
        tun = [c for c in found if c != PROXIFIER]
        g.conflict = T.conflict.title.format(names=", ".join(found)) if found else ""
        self._note.show(_note("\n".join([T.conflict.proxifier] * (PROXIFIER in found)
                                         + [T.conflict.tun.format(names=", ".join(tun))] * bool(tun))))
        group = ctrl.store.groups.get(self._group) if self._group else None
        self._group = group.id if group else ""
        g.filter = T.rules.filter.format(name=group_title(group)) if group else ""
        q = g.search.strip().lower()
        rules = [r for r in ctrl.store.rules if (not group or r.action == GROUP and r.group_id == group.id)
                 and (not q or _fits(r, q))]
        down = rule_speeds(ctrl)
        g.others = self._rule_row(ctrl.store.rules.others, down)
        g.empty = "" if rules else T.rules.not_found if q else T.rules.filter_empty if group else T.rules.empty
        shown, self._near = [], {}
        number = {r.id: i for i, r in enumerate(ctrl.store.rules.sites, 1)}
        for key, plain, part in _rule_sections(rules):
            ids = [r.id for r in part]
            self._near |= {i: (above, below) for above, i, below in zip(["", *ids], ids, [*ids[1:], ""])}
            model = self._models.get(key) or Rows()
            model.show([self._rule_row(r, down, number.get(r.id, 0)) for r in part])
            shown.append({"key": key, "plain": plain, "title": "" if plain else T.rules.sites,
                          "detail": "" if plain else T.rules.sites_hint, "detail_tone": GREY, "dot_tone": "",
                          "count": str(len(part)), "collapsed": key in self._collapsed, "rules": model})
        self._models = {s["key"]: s["rules"] for s in shown}
        self._rows.show(shown)

    def _rule_row(self, r: Rule, down: dict[str, float], number: int = 0) -> dict:
        """number — место правила сайтов и сетей в порядке проверки (на квадрате вместо буквы)."""
        t = rule_target(self._win.ctrl, r)
        title = rule_title(r)
        if number:
            path = rule_conditions(r) if r.name else ""
        else:  # пути и имена exe — если заголовок не они сами
            path = _short(r.processes) if r.name or any(exe_name(p) != p for p in r.processes) else ""
        store = self._win.ctrl.store
        letter = str(number) if number else title[:1].upper()
        return t | {"id": r.id, "key": _target_key(store, r), "letter": letter, "hue": app_hue(title),
                    "title": title, "path": path, "enabled": r.enabled and not _off_group(store, r),
                    "traffic": T.groups.down.format(value=fmt_speed(down[r.id])) if r.id in down else ""}

    # --- обработчики ---

    def _on_clear_filter(self) -> None:
        self.show_group("")

    def _on_search(self, _text: str) -> None:
        self.refresh()

    def _on_fold(self, key: str) -> None:
        self._collapsed ^= {key}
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
        self._win.ctrl.rules.set_enabled(rule_id, on)

    def _on_route(self, rule_id: str) -> None:
        if rule := self._win.ctrl.store.rules.get(rule_id):
            self._win.dialogs.target(rule, self._on_route_group, self._on_route_server, self._on_route_action)

    def _on_route_group(self, rule_id: str, group_id: str) -> None:
        self._win.ctrl.rules.route_to_group(rule_id, group_id)

    def _on_route_server(self, rule_id: str, server: Server) -> None:
        self._win.ctrl.apps.move_to_server([rule_id], server)

    def _on_route_action(self, rule_id: str, action: str) -> None:
        self._win.ctrl.rules.route_direct(rule_id, action)

    def _on_add(self, kind: str) -> None:
        """kind — site или app."""
        self._win.dialogs.rule(self._on_save, site=kind == "site")

    def _on_save(self, rule: Rule) -> None:
        self._win.ctrl.rules.save(rule)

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
        """«Сгруппировать с ›»: правила приложений с той же целью (RuleList.mergeable), при нескольких — сначала все."""
        rules = self._win.ctrl.store.rules.mergeable(rule_id)
        each = [Item(rule_title(r), lambda r=r: self._on_merge(rule_id, {r.id}),
                     hint=str(len(r.processes)) if len(r.processes) > 1 else "") for r in rules]
        every = Item(T.rules.merge_all.format(n=len(rules)), lambda: self._on_merge(rule_id, {r.id for r in rules}))
        return [every, "-", *each] if len(rules) > 1 else each

    def _on_menu(self, rule_id: str) -> None:
        """«···» и правый клик по строке правила. Шапка — куда идёт трафик, удаление — корзина в ней. «Выше» и «Ниже» —
        мимо соседа в разделе (скрытые поиском остаются на месте); у правила сайтов и сетей ещё «Дублировать»,
        у правила приложений — «Сгруппировать с» и «Разгруппировать»."""
        if not (rule := self._win.ctrl.store.rules.get(rule_id)):
            return
        site = is_site(rule)
        up, down = self._near.get(rule_id, ("", ""))
        merge = self._merge_items(rule_id)
        t = rule_target(self._win.ctrl, rule)
        head = MenuHead(rule_title(rule), "", "", " · ".join(x for x in (t["target"], t["detail"]) if x),
                        lambda: self._on_delete(rule), T.rules.delete_title)
        self._win.menu([
            Item(T.rules.menu_edit, lambda: self._on_open(rule_id), "pencil"),
            site and Item(T.rules.menu_duplicate, lambda: self._on_duplicate(rule_id), "copy"),
            bool(merge) and Item(T.rules.menu_merge, merge, "merge"),
            len(rule.processes) > 1 and Item(T.rules.menu_split, lambda: self._on_split(rule_id), "split",
                                             str(len(rule.processes))),
            up and Item(T.rules.menu_up, lambda: self._on_move(rule_id, up), "up"),
            down and Item(T.rules.menu_down, lambda: self._on_move(rule_id, down), "down"),
        ], head=head)
