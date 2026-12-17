"""Маршрутизация по приложениям: правила store → план (engine.routing.plan) → пользователи хаба xray (Ports)
и sing-box (Tun); правила адресов и сетей с via_ports — ещё и правила портов в xray (Ports). Правило приложений
с children получает и имена exe потомков его приложений (Children)."""
from __future__ import annotations

from engine.routing.plan import Plan, Planner, Route, port_rule
from engine.xray.config import PortRule
from app.state.models import GROUP, Rule
from app.state.store import Store
from .children import Children, Origin, Spec
from .ports import Ports
from .tun import Tun


class Routing:
    """sync — в пуле ops контроллера после Ports.apply: цели правил зависят от серверов групп в ядре, пользователи
    хаба уходят в xray до применения плана в sing-box (трафик слота, ещё не отведённого в порт, хаб отклоняет).
    rule_of и targets — из GUI, по последнему плану; origins — по последнему опросу Children."""

    def __init__(self, store: Store, ports: Ports, tun: Tun, children: Children) -> None:
        self._store, self._ports, self._tun, self._children = store, ports, tun, children
        self._planner = Planner()
        self._inherited: dict[str, list[str]] = {}  # id правила → имена exe потомков (Children.update)

    @property
    def targets(self) -> dict[str, int | str]:
        """id правила → цель в последнем плане: порт, DIRECT или BLOCK."""
        plan = self._planner.current
        return {e.rule_id: e.target for e in plan.entries.values()} if plan else {}

    def rule_of(self, chains: list[str]) -> str:
        """id правила соединения по chains Clash API; '' — не правило."""
        e = plan.entry_of(chains) if (plan := self._planner.current) else None
        return e.rule_id if e else ""

    def origins(self, procs: list[tuple[str, str, tuple[tuple[int, float], ...]]]) -> list[Origin]:
        """Как процессы соединений попали в правила: Children.origins."""
        return self._children.origins(procs)

    def sync(self) -> None:
        """План → пользователи хаба xray и порты (Ports.push) → sing-box. sing-box не нужен или не запустится —
        плана нет. После остановки sing-box — новая раскладка: выбор selector из cache.db прежнего запуска
        не подхватится. План и правила портов считаются до применения портов; сервер группы не поднялся (xray
        не принял) — пересчитываются. sing-box получает и порты, где ядро сменило сервер: их соединения закрываются.
        Имена потомков — по последнему опросу Children: появился или ушёл потомок — он снова вызывает sync."""
        s = self._store.settings
        ready = self._tun.ready(s)
        if self._tun.pop_stopped() or not ready:
            self._planner.new_layout()
        apps = [(r, self._store.rule_on(r)) for r in self._store.rules if r.processes] if ready else []
        specs = [Spec(r.id, tuple(r.processes), on and s.children and r.children)
                 for r, on in sorted(apps, key=lambda a: not a[1])]  # недействующие — в конце
        self._inherited = self._children.update(specs, ready and s.block_unknown, s.process_poll)
        plan = self._make_plan() if ready else None
        port_rules = self._rules_for_ports()
        self._ports.set_app_users(plan.app_rules if plan else {})
        self._ports.set_port_rules(port_rules)
        switched = self._ports.push()
        again, rules_again = (self._make_plan() if plan else None), self._rules_for_ports()
        if again != plan or rules_again != port_rules:
            plan = again
            self._ports.set_app_users(plan.app_rules if plan else {})
            self._ports.set_port_rules(rules_again)
            switched |= self._ports.push()
        self._tun.update(s, plan, switched)

    def _as_routes(self, rules: list[Rule]) -> list[Route]:
        inherited = self._inherited
        return [Route(self._target(r), r.processes + inherited.get(r.id, []), r.domains, r.ip_cidr, r.ports, r.id)
                for r in rules]

    def _make_plan(self) -> Plan:
        """Правила приложений и правила адресов и сетей с via_tun."""
        rules = self._store.rules
        on = [r for r in rules if self._store.rule_on(r) and (r.processes or r.via_tun)]
        return self._planner.plan(self._as_routes(on), Route(self._target(rules.others), id=rules.others.id),
                                  self._ports.hub_port, self._ports.secret)

    def _rules_for_ports(self) -> list[PortRule]:
        """Правила адресов и сетей с via_ports — правила портов групп в xray, без TUN тоже. Открытые соединения
        портов правка не закрывает."""
        on = [r for r in self._store.rules if self._store.rule_on(r) and not r.processes and r.via_ports]
        return [pr for r in self._as_routes(on) if (pr := port_rule(r))]

    def _target(self, rule: Rule) -> int | str:
        """Куда правило отправляет трафик сейчас: порт группы, DIRECT или BLOCK."""
        if rule.action != GROUP:
            return rule.action
        g = self._store.groups.get(rule.group_id)
        return g.port if g and self._ports.route_up(g) else self._store.settings.on_port_down
