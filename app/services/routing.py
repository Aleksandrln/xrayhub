"""Маршрутизация по приложениям: правила store → план (engine.routing.plan) → пользователи хаба xray (Ports)
и sing-box (Tun)."""
from __future__ import annotations

from engine.routing.plan import Plan, Planner, Route
from app.state.models import GROUP, Rule
from app.state.store import Store
from .ports import Ports
from .tun import Tun


class Routing:
    """sync — в пуле ops контроллера после Ports.apply: цели правил зависят от серверов групп в ядре, пользователи
    хаба уходят в xray до применения плана в sing-box (трафик слота, ещё не отведённого в порт, хаб отклоняет).
    rule_of и targets — из GUI, по последнему плану."""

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
        """План → пользователи хаба xray и порты (Ports.push) → sing-box. sing-box не нужен или не запустится —
        плана нет. После остановки sing-box — новая раскладка: выбор selector из cache.db прежнего запуска
        не подхватится. План считается до применения портов; сервер группы не поднялся (xray не принял) — план
        пересчитывается. sing-box получает и порты, где ядро сменило сервер: их соединения закрываются."""
        s = self._store.settings
        ready = self._tun.ready(s)
        if self._tun.pop_stopped() or not ready:
            self._planner.new_layout()
        plan = self._make_plan() if ready else None
        self._ports.set_app_users(plan.app_rules if plan else {})
        switched = self._ports.push()
        if plan and (again := self._make_plan()) != plan:
            plan = again
            self._ports.set_app_users(plan.app_rules)
            switched |= self._ports.push()
        self._tun.update(s, plan, switched)

    def _make_plan(self) -> Plan:
        rules = self._store.rules
        routes = [Route(self._target(r), r.processes, r.domains, r.ip_cidr, r.ports, r.id)
                  for r in rules if r.enabled]
        return self._planner.plan(routes, Route(self._target(rules.others), id=rules.others.id),
                                  self._ports.hub_port, self._ports.secret)

    def _target(self, rule: Rule) -> int | str:
        """Куда правило отправляет трафик сейчас: порт группы, DIRECT или BLOCK."""
        if rule.action != GROUP:
            return rule.action
        g = self._store.groups.get(rule.group_id)
        return g.port if g and self._ports.route_up(g) else self._store.settings.on_port_down
