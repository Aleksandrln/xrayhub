"""Логика приложения между хранилищем, ядрами и GUI.

Controller — оркестр: создаёт службы (ports, tun, pings, conns, загрузка подписок) и команды GUI по областям
(subs, groups, autos, rules, probe), приводит ядро и маршрутизацию к состоянию store. У каждой службы свой пул
потоков (common.threads.ThreadPool); GUI получает события из self.events (queue) и читает состояние служб из
своего потока.
"""
from __future__ import annotations

import queue
from dataclasses import replace
from typing import Protocol

from common.threads import ThreadPool
from engine import exes
from engine.routing.plan import Plan, Route
from engine.xray.probe import Pings
from .actions.autos import Autos
from .actions.changes import Changes
from .actions.groups import Groups
from .actions.probe import Probe
from .actions.rules import Rules
from .actions.subs import Subscriptions
from .services.conns import Connections
from .services.loader import Loader
from .services.ports import Ports
from .services.tun import Tun
from .state.models import CORE_SETTINGS, GROUP, Rule, Settings, View
from .state.store import Store


class PostEvent(Protocol):
    """Событие для GUI: kind — ключ MainWindow._events, args — его аргументы. Службы и команды получают
    Controller.post_event и импортируют этот тип под TYPE_CHECKING: контроллер сам импортирует их."""

    def __call__(self, kind: str, /, *args: object) -> None: ...


class Controller:
    def __init__(self, store: Store) -> None:
        self.store = store
        self.events: queue.Queue[tuple] = queue.Queue()
        s = store.settings
        if not s.xray_path:
            s.xray_path = exes.find_exe("xray")
        if not s.singbox_path:
            s.singbox_path = exes.find_exe("sing-box", s.xray_path)
        self.ports = Ports(s, self.post_event)
        self.tun = Tun(s, store.singbox_config, self.post_event)
        self.pings = Pings(self.post_event)
        self.conns = Connections(self.post_event)
        self._loader = Loader(store, self.post_event, self.sync)
        self._ops = ThreadPool("ops", 1, self.post_event)   # порты, затем маршрутизация — строго по очереди
        changes = Changes(store, self.post_event, self.sync)
        self.subs = Subscriptions(store, changes, self._loader)
        self.groups = Groups(store, changes)
        self.autos = Autos(store, changes, self.ports)
        self.rules = Rules(store, changes)
        self.probe = Probe(store, changes, self.pings, self.ports)

    def post_event(self, kind: str, *args: object) -> None:
        self.events.put((kind, *args))

    def xray_ok(self) -> tuple[bool, str]:
        return exes.check_xray(self.store.settings.xray_path)

    # --- настройки и вид окна ---

    def update_settings(self, new: Settings) -> None:
        """Сохранить настройки; изменения конфига ядра перезапускают его, sing-box получает новый конфиг."""
        old, self.store.settings = self.store.settings, new
        self.store.save()
        self.post_event("groups")  # адрес прослушивания в карточках групп
        if old.singbox_path != new.singbox_path:
            self.tun.replace(new.singbox_path)
        if any(getattr(old, f) != getattr(new, f) for f in CORE_SETTINGS):
            self.restart_core()
        else:
            self._resync_routing()

    def set_collapsed(self, section_id: str, on: bool) -> None:
        """section_id — id подписки или «группировка:ключ» раздела списка серверов."""
        (self.store.collapsed.add if on else self.store.collapsed.discard)(section_id)
        self.store.save()

    def set_view(self, **changes: object) -> View:
        """Поля вида окна (models.View) → state.json."""
        self.store.view = replace(self.store.view, **changes)
        self.store.save()
        return self.store.view

    # --- ядро ---

    def sync(self) -> None:
        """Привести ядро к желаемому состоянию: включённые группы → порты в xray, затем правила → sing-box."""
        self._ops.submit(self._sync)

    def _sync(self) -> None:
        want = {g.port: srv for g in self.store.groups
                if g.enabled and g.port and (srv := self.store.catalog.resolve(g))}
        try:
            self.ports.apply(want, self.store.settings.listen)
        finally:
            self._sync_routing()

    def restart_core(self) -> None:
        """Пересоздать ядро (после смены пути к xray, loglevel, адреса прослушивания)."""
        self._ops.submit(self._restart_core)

    def _restart_core(self) -> None:
        self.ports.restart(self.store.settings)
        self._sync()

    # --- маршрутизация по приложениям ---

    def _rule_target(self, rule: Rule, hub: bool) -> int | str:
        """Куда правило отправляет трафик сейчас: локальный порт, DIRECT или BLOCK; hub — через хаб xray можно."""
        if rule.action != GROUP:
            return rule.action
        g = self.store.groups.get(rule.group_id)
        return g.port if hub and g and self.ports.group_up(g) else self.store.settings.on_port_down

    def _resync_routing(self) -> None:
        self._ops.submit(self._sync_routing)

    def _sync_routing(self) -> None:
        """В пуле _ops: цели правил зависят от поднятых портов. Хаб xray ставится до sing-box: трафик слота, ещё
        не отведённого в порт, xray блокирует. Порт хаба занят другой программой — другой порт; не поднялся и он —
        правила через прокси получают on_port_down."""
        plan = self._routing_plan(hub=True)
        if plan and self.ports.hub_busy:
            self.tun.move_hub()
            plan = self._routing_plan(hub=True)
        if plan and self.ports.hub_busy:
            plan = self._routing_plan(hub=False)
        self.tun.update(self.store.settings, plan)

    def _routing_plan(self, hub: bool) -> Plan | None:
        """hub — хаб xray нужен: иначе цели через прокси — on_port_down, хаба нет."""
        routes = [Route(self._rule_target(r, hub), r.processes, r.domains, r.ip_cidr, r.ports, r.id)
                  for r in self.store.rules if r.enabled]
        others = self.store.rules.others
        plan = self.tun.plan(self.store.settings, routes, Route(self._rule_target(others, hub), id=others.id))
        self.ports.set_hub(self.tun.hub(plan) if hub else None)
        return plan

    def set_routing(self, on: bool) -> None:
        """Включение переключателем снова разрешает запрос UAC, если прежний был отклонён."""
        if on:
            self.tun.allow_uac()
        self.store.settings.routing_enabled = on
        self.store.save()
        self.post_event("tun")
        self._resync_routing()

    # --- соединения (Clash API) ---

    def poll_connections(self, procs: bool = False) -> None:
        """procs — искать процессы соединений (страница «Соединения»)."""
        self.conns.poll(self.tun.api, procs)

    def disconnect(self, ids: list[str] | None = None) -> None:
        """Разорвать соединения по id; None — все."""
        self.conns.disconnect(self.tun.api, ids)

    def close(self) -> None:
        """Задачи пулов отменяются до остановки процессов, чтобы ожидающая задача не запустила их снова."""
        self.store.save()
        for part in (self._ops, self._loader, self.pings, self.conns):
            part.close()
        self.tun.close()
        self.ports.close()
