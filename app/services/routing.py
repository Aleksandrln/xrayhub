"""Маршрутизация по приложениям: правила store → роутер sing-box (Tun); правила адресов и сетей с via_ports — ещё
и правила портов в xray (Ports)."""
from __future__ import annotations

from pathlib import Path

from engine import exes
from engine.routing.plan import DIRECT, Route, port_rule, router_state
from engine.xray.config import PortRule
from app.state.models import GROUP, Rule
from app.state.store import Store
from .ports import Ports
from .tun import Tun


class Routing:
    """sync — в пуле ops контроллера после Ports.apply: цели правил зависят от серверов групп в ядре."""

    def __init__(self, store: Store, ports: Ports, tun: Tun) -> None:
        self._store, self._ports, self._tun = store, ports, tun

    def sync(self) -> None:
        """Группы и правила портов → xray (Ports.push), затем правила → роутер. Правила портов считаются до применения
        групп; сервер группы не поднялся (xray не принял) — ещё раз после него."""
        s = self._store.settings
        rules = self._rules_for_ports()
        self._push(rules)
        if (again := self._rules_for_ports()) != rules:
            self._push(again)
        self._tun.update(s, self._state() if self._tun.ready(s) else None)

    def _push(self, rules: list[PortRule]) -> None:
        self._ports.set_port_rules(rules)
        self._ports.push()

    def _state(self) -> dict:
        """Правила приложений и правила адресов и сетей с via_tun. Недействующие правила приложений — тоже: их
        приложения, запущенные программой другого правила, его не наследуют."""
        store = self._store
        routes = [self._route(r) for r in store.rules if r.processes or r.via_tun and store.rule_on(r)]
        protect = {exes.exe_name(exes.XRAY), Path(store.settings.xray_path).name} - {""}
        return router_state(routes, self._target(store.rules.others), self._ports.hub_groups(), self._ports.hub_port,
                            sorted(protect))

    def _rules_for_ports(self) -> list[PortRule]:
        """Правила адресов и сетей с via_ports — правила портов групп в xray, без TUN тоже. Открытые соединения
        портов правка не закрывает."""
        on = [r for r in self._store.rules if self._store.rule_on(r) and not r.processes and r.via_ports]
        return [pr for r in on if (pr := port_rule(self._route(r)))]

    def _route(self, r: Rule) -> Route:
        on = self._store.rule_on(r)
        return Route(r.id, self._target(r) if on else DIRECT, r.processes, r.domains, r.ip_cidr, r.ports,
                     r.children and self._store.settings.children, not on)

    def _target(self, rule: Rule) -> str:
        """Куда правило отправляет трафик сейчас: id группы, DIRECT или BLOCK."""
        if rule.action != GROUP:
            return rule.action
        g = self._store.groups.get(rule.group_id)
        return g.id if g and self._ports.route_up(g) else self._store.settings.on_port_down
