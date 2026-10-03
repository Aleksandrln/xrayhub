"""Страница «Правила»: приложения и куда идёт их трафик (группа, отдельный сервер — автогруппа, напрямую, блок),
маршрутизация через sing-box — переключатель, статус. Фильтр — правила одной группы («Приложения группы»)."""
from __future__ import annotations

from typing import TYPE_CHECKING

from app.models import GROUP, Rule
from common.parser.models import Server
from engine.singconf import BLOCK, DIRECT
from gui.kit.flags import flag
from gui.kit.texts import T
from gui.kit.theme import GREY, RED, fmt_speed
from gui.kit.ui import Rows
from gui.present import action_name, exe_name, group_title, rule_target, rule_title, tun_status

if TYPE_CHECKING:
    from gui.window import MainWindow


def _short(items: list) -> str:
    return ", ".join(map(str, items))


def _matches(rule: Rule, path: str) -> bool:
    """Процесс соединения подходит под приложения правила: имя exe или полный путь, без учёта регистра."""
    name, path = exe_name(path).lower(), path.lower()
    return any(p.lower() in (name, path) for p in rule.processes)


class RulesPage:
    def __init__(self, win: "MainWindow") -> None:
        self._win = win
        self._rows = Rows()
        self._selected: str | None = None
        self._group = ""  # фильтр: id группы, "" — все правила
        win.ui.Rules.rows = self._rows
        win.bind(win.ui.Rules, add=self._on_add, edit=self._on_edit, duplicate=self._on_duplicate,
                 remove=self._on_delete, up=self._on_up, down=self._on_down, routing_changed=win.on_set_routing,
                 default_menu=self._on_default_menu, select=self._on_select, open=self._on_open, menu=self._on_menu,
                 toggle=self._on_toggle, route=self._on_route, clear_filter=self._on_clear_filter)

    def show_group(self, group_id: str) -> None:
        """Только правила группы group_id; "" — все."""
        self._group = group_id
        self.refresh()

    def rebuild(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        """Состояние sing-box, куда сейчас идёт трафик каждого приложения и его скорость."""
        ctrl, g = self._win.ctrl, self._win.ui.Rules
        s = ctrl.store.settings
        g.routing = s.routing_enabled
        g.default_text = action_name(s.default_action)
        g.default_tone = RED if s.default_action == BLOCK else GREY
        g.status, g.status_tone = tun_status(ctrl)
        group = ctrl.store.group(self._group) if self._group else None
        self._group = group.id if group else ""
        g.filter = T.rules.filter.format(name=group_title(group)) if group else ""
        rules = [r for r in ctrl.store.rules if not group or r.action == GROUP and r.group_id == group.id]
        if self._selected not in {r.id for r in rules}:
            self._selected = None
        down = self._speeds()
        rows = []
        for r in rules:
            t = rule_target(ctrl, r)
            title = rule_title(r)
            # пути и имена exe — если заголовок не они сами
            procs = _short(r.processes) if r.name or any(exe_name(p) != p for p in r.processes) else ""
            path = " · ".join(x for x in (procs or (not r.processes and T.rules.any),
                                          _short(r.domains + r.ip_cidr + r.ports)) if x)
            rows.append({"id": r.id, "letter": title[:1].upper(), "title": title, "path": path,
                         "enabled": r.enabled, "selected": r.id == self._selected, "target": t["target"],
                         "detail": t["detail"], "detail_tone": t["detail_tone"], "dot_tone": t["dot_tone"],
                         "auto": t["auto"], "flag": flag(t["cc"]),
                         "traffic": f"↓ {fmt_speed(down[r.id])}" if r.id in down else ""})
        self._rows.show(rows)

    def _speeds(self) -> dict[str, float]:
        """id правила → скорость загрузки его соединений: соединение относится к первому включённому правилу,
        под приложения которого подходит его процесс."""
        ctrl = self._win.ctrl
        rules = [r for r in ctrl.store.rules if r.enabled and r.processes]
        out: dict[str, float] = {}
        for c in ctrl.conns.items:
            speed = ctrl.conns.speeds.get(c.get("id", ""))
            path = (c.get("metadata") or {}).get("processPath", "")
            if speed and path and (r := next((r for r in rules if _matches(r, path)), None)):
                out[r.id] = out.get(r.id, 0) + speed.down
        return out

    def _current(self) -> Rule | None:
        return self._win.ctrl.store.rule(self._selected) if self._selected else None

    # --- обработчики ---

    def _on_clear_filter(self) -> None:
        self.show_group("")

    def _on_select(self, rule_id: str) -> None:
        self._selected = rule_id
        self.refresh()

    def _on_open(self, rule_id: str) -> None:
        self._on_select(rule_id)
        self._on_edit()

    def _on_toggle(self, rule_id: str, on: bool) -> None:
        self._win.ctrl.set_rule_enabled(rule_id, on)

    def _on_route(self, rule_id: str) -> None:
        if rule := self._win.ctrl.store.rule(rule_id):
            self._win.dialogs.target(rule, self._on_route_group, self._on_route_server, self._on_route_action)

    def _on_route_group(self, rule_id: str, group_id: str) -> None:
        self._win.ctrl.route_to_group(rule_id, group_id)

    def _on_route_server(self, rule_id: str, server: Server) -> None:
        self._win.ctrl.route_to_server(rule_id, server)

    def _on_route_action(self, rule_id: str, action: str) -> None:
        self._win.ctrl.route_direct(rule_id, action)

    def _on_default_menu(self) -> None:
        current = self._win.ctrl.store.settings.default_action
        self._win.menu([
            (action_name(DIRECT), lambda: self._on_default(DIRECT), current == DIRECT),
            (action_name(BLOCK), lambda: self._on_default(BLOCK), current == BLOCK),
        ])

    def _on_default(self, action: str) -> None:
        self._win.ctrl.set_default_action(action)
        self.refresh()

    def _on_add(self) -> None:
        self._win.dialogs.rule(self._on_save)

    def _on_edit(self) -> None:
        if rule := self._current():
            self._win.dialogs.rule(self._on_save, rule)

    def _on_save(self, rule: Rule) -> None:
        self._selected = rule.id
        self._win.ctrl.save_rule(rule)

    def _on_duplicate(self) -> None:
        if (rule := self._current()) and (copy := self._win.ctrl.duplicate_rule(rule.id)):
            self._selected = copy.id
            self.refresh()

    def _on_delete(self) -> None:
        if rule := self._current():
            self._win.confirm(T.rules.delete_title, T.rules.delete_ask.format(name=rule_title(rule)),
                              self._on_delete_confirmed)

    def _on_delete_confirmed(self) -> None:
        if rule := self._current():
            self._win.ctrl.remove_rule(rule.id)

    def _on_up(self) -> None:
        if rule := self._current():
            self._win.ctrl.move_rule(rule.id, -1)

    def _on_down(self) -> None:
        if rule := self._current():
            self._win.ctrl.move_rule(rule.id, 1)

    def _on_menu(self, rule_id: str) -> None:
        self._on_select(rule_id)
        self._win.menu([
            (T.rules.menu_route, lambda: self._on_route(rule_id)),
            (T.rules.menu_edit, self._on_edit),
            (T.rules.menu_duplicate, self._on_duplicate),
            (T.rules.menu_up, self._on_up),
            (T.rules.menu_down, self._on_down),
            "-",
            (T.rules.menu_delete, self._on_delete),
        ])
