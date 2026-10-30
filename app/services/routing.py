"""Маршрутизация по приложениям: правила store → план (engine.routing.plan) → хаб в xray (Ports) и sing-box (Tun)."""
from __future__ import annotations

from engine.routing import plan as routing
from engine.routing.plan import Plan, Planner, Route
from app.state.models import GROUP, Rule
from app.state.store import Store
from .ports import Ports
from .tun import Tun


class Routing:
    """sync — в пуле ops контроллера после Ports.apply: цели правил зависят от портов, хаб уходит в xray вместе
    с портами до применения плана в sing-box (трафик слота, ещё не отведённого в порт, xray блокирует). rule_of
    и targets — из GUI, по последнему плану."""

    def __init__(self, store: Store, ports: Ports, tun: Tun) -> None:
        self._store, self._ports, self._tun = store, ports, tun
        self._planner = Planner()

    @property
    def targets(self) -> dict[str, int | str]:
        """id правила → цель в последнем плане: порт, DIRECT или BLOCK."""
        plan = self._planner.current
        return {e.rule_id: e.target for e in plan.entries.values()} if plan else {}

    def rule_of(self, chains: list[str]) -> str:
        """id правила соединения по chains Clash API; '' — не правило."""
        e = plan.entry_of(chains) if (plan := self._planner.current) else None
        return e.rule_id if e else ""

    def sync(self) -> None:
        """План → хаб xray и sing-box. sing-box не нужен или не запустится — плана нет, хаба нет. После остановки
        sing-box — новая раскладка: выбор selector из cache.db прежнего запуска не подхватится. План считается
        до применения портов; порт группы не поднялся (занят, xray не принял сервер) — план пересчитывается.
        Порт хаба занят другой программой — другой порт; не поднялся и он — правила через прокси получают
        on_port_down."""
        s = self._store.settings
        ready = self._tun.ready(s)
        if self._tun.pop_stopped() or not ready:
            self._planner.new_layout()
        plan = None
        if ready:
            plan = self._push(hub=True)
            if self._ports.hub_busy:
                self._planner.new_layout(hub_port=True)
                plan = self._push(hub=True)
            if self._ports.hub_busy:
                plan = self._push(hub=False)
            elif self._make_plan(hub=True) != plan:
                plan = self._push(hub=True)
        else:
            self._ports.set_hub(None)
        self._tun.update(s, plan)

    def _push(self, hub: bool) -> Plan:
        """План и его хаб → xray (вместе с портами из Ports.apply)."""
        plan = self._make_plan(hub)
        self._ports.set_hub(routing.hub(plan) if hub else None)
        return plan

    def _make_plan(self, hub: bool) -> Plan:
        """hub — хаб xray нужен: иначе цели через прокси — on_port_down."""
        rules = self._store.rules
        routes = [Route(self._target(r, hub), r.processes, r.domains, r.ip_cidr, r.ports, r.id)
                  for r in rules if r.enabled]
        return self._planner.plan(routes, Route(self._target(rules.others, hub), id=rules.others.id))

    def _target(self, rule: Rule, hub: bool) -> int | str:
        """Куда правило отправляет трафик сейчас: локальный порт, DIRECT или BLOCK; hub — через хаб xray можно."""
        if rule.action != GROUP:
            return rule.action
        g = self._store.groups.get(rule.group_id)
        return g.port if hub and g and self._ports.group_up(g) else self._store.settings.on_port_down
