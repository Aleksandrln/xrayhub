"""Логика приложения между хранилищем, ядрами и GUI.

Controller — оркестр: меняет store по действиям GUI и раздаёт работу частям (ports, tun, pings, conns,
загрузка подписок). У каждой части свой пул потоков (common.threads.ThreadPool); GUI получает события из
self.events (queue) и читает состояние частей из своего потока.
"""
from __future__ import annotations

import queue
from typing import Protocol

from common.parser.models import Server
from common.parser.parse import parse_text, subscription_url
from common.runtime import exes
from common.threads import ThreadPool
from engine import singconf
from engine.probe import Pings
from .conns import Connections
from .models import CORE_SETTINGS, PORT, Binding, Rule, Settings, Subscription
from .ports import Ports
from .store import MANUAL, Store
from .subs import Loader
from .tun import Tun


class Emit(Protocol):
    """Событие для GUI: kind — ключ MainWindow._events, args — его аргументы. Части получают Controller.emit
    и импортируют этот тип под TYPE_CHECKING: контроллер сам импортирует части."""

    def __call__(self, kind: str, /, *args: object) -> None: ...


def _unique_name(url: str, taken: set[str]) -> str:
    """Домен из URL; занятое имя получает номер: «a.example.ru (2)»."""
    name = url.split("/")[2] if "://" in url else url
    base, i = name, 2
    while name in taken:
        name, i = f"{base} ({i})", i + 1
    return name


class Controller:
    def __init__(self, store: Store) -> None:
        self.store = store
        self.events: queue.Queue[tuple] = queue.Queue()
        s = store.settings
        if not s.xray_path:
            s.xray_path = exes.find_exe("xray")
        if not s.singbox_path:
            s.singbox_path = exes.find_exe("sing-box", s.xray_path)
        self.ports = Ports(s, self.emit)
        self.tun = Tun(s, store.path.parent / "sing-box.json", self.emit)
        self.pings = Pings(self.emit)
        self.conns = Connections(self.emit)
        self._loader = Loader(store, self.emit, self.sync)
        self._ops = ThreadPool("ops", 1, self.emit)   # порты, затем маршрутизация — строго по очереди

    # --- вспомогательное ---

    def emit(self, kind: str, *args: object) -> None:
        self.events.put((kind, *args))

    def xray_ok(self) -> tuple[bool, str]:
        return exes.check_xray(self.store.settings.xray_path)

    def update_settings(self, new: Settings) -> None:
        """Сохранить настройки; изменения конфига ядра перезапускают его, sing-box получает новый конфиг."""
        old, self.store.settings = self.store.settings, new
        self.store.save()
        self.emit("bindings")  # адрес прослушивания в карточках портов
        if old.singbox_path != new.singbox_path:
            self.tun.replace(new.singbox_path)
        if any(getattr(old, f) != getattr(new, f) for f in CORE_SETTINGS):
            self.restart_core()
        else:
            self._resync_routing()

    # --- подписки ---

    def add_subscription(self, sub: Subscription) -> None:
        """Пустое имя заменяется доменом из URL."""
        if not sub.name:
            sub.name = _unique_name(sub.url, {s.name for s in self.store.subscriptions})
        self.store.subscriptions.append(sub)
        self.store.servers[sub.id] = []
        self.store.save()
        self.emit("groups")
        self.refresh(sub.id)

    def update_subscription(self, sub: Subscription) -> None:
        """Заменить подписку с тем же id."""
        self.store.subscriptions = [sub if s.id == sub.id else s for s in self.store.subscriptions]
        self.store.save()
        self.emit("groups")
        self.refresh(sub.id)

    def remove_subscription(self, sub_id: str) -> None:
        self.store.remove_subscription(sub_id)
        self.store.save()
        self.emit("groups")
        self._bindings_changed()

    def set_collapsed(self, sub_id: str, on: bool) -> None:
        (self.store.collapsed.add if on else self.store.collapsed.discard)(sub_id)
        self.store.save()

    def refresh(self, sub_id: str) -> None:
        if sub := self.store.subscription(sub_id):
            self._loader.refresh(sub)

    def refresh_all(self) -> None:
        for s in self.store.subscriptions:
            self.refresh(s.id)

    def add_manual(self, text: str) -> int:
        """Серверы из текста → «Ручные»; ссылки на подписки (https://…, happ://add/…) → подписки.
        Возвращает число добавленных серверов и подписок."""
        lines = text.splitlines()
        known = {s.url for s in self.store.subscriptions}
        urls = [u for u in dict.fromkeys(map(subscription_url, lines)) if u and u not in known]
        for url in urls:
            self.add_subscription(Subscription("", url))
        text = "\n".join(line for line in lines if not subscription_url(line))
        if not text.strip():
            return len(urls)
        servers, errors = parse_text(text)
        existing = {s.id for s in self.store.servers[MANUAL]}
        new = [s for s in servers if s.id not in existing]
        self.store.set_servers(MANUAL, self.store.servers[MANUAL] + new)
        self.store.save()
        self.emit("groups")
        if errors:
            self.emit("error", "Не распознано: " + "; ".join(errors[:3]))
        return len(new) + len(urls)

    def remove_manual_server(self, server_id: str) -> None:
        self.store.servers[MANUAL] = [s for s in self.store.servers[MANUAL] if s.id != server_id]
        self.store.save()
        self.emit("group", MANUAL)

    # --- порты ---

    def add_binding(self, sub_id: str, server: Server | None = None) -> Binding:
        lst = self.store.servers.get(sub_id) or []
        server = server or (lst[0] if lst else None)
        b = Binding(port=self.store.next_port(), sub_id=sub_id,
                    server_id=server.id if server else "", server_name=server.name if server else "",
                    enabled=server is not None)
        self.store.bindings.append(b)
        self._bindings_changed()
        return b

    def assign(self, binding_id: str, server: Server) -> None:
        if b := self.store.binding(binding_id):
            b.server_id, b.server_name, b.enabled = server.id, server.name, True
            self._bindings_changed()

    def set_enabled(self, binding_id: str, on: bool) -> None:
        if b := self.store.binding(binding_id):
            b.enabled = on
            self._bindings_changed()

    def set_all(self, on: bool) -> None:
        for b in self.store.bindings:
            b.enabled = on and bool(b.server_id)
        self._bindings_changed()

    def set_port(self, binding_id: str, port: int) -> str:
        """'' или текст ошибки."""
        if not 1 <= port <= 65535:
            return "порт должен быть от 1 до 65535"
        if any(x.port == port and x.id != binding_id for x in self.store.bindings):
            return f"порт {port} уже используется другой привязкой"
        if b := self.store.binding(binding_id):
            b.port = port
            self._bindings_changed()
        return ""

    def remove_binding(self, binding_id: str) -> None:
        self.store.bindings = [b for b in self.store.bindings if b.id != binding_id]
        self._bindings_changed()

    def port_up(self, binding_id: str) -> bool:
        """Порт передан ядру и не занят другой программой: на него можно слать трафик."""
        b = self.store.binding(binding_id)
        return bool(b and self.ports.up(b.port))

    def _bindings_changed(self) -> None:
        self.store.save()
        self.emit("bindings")
        self.sync()

    # --- ядро ---

    def sync(self) -> None:
        """Привести ядро к желаемому состоянию: включённые привязки → порты в xray, затем правила → sing-box."""
        self._ops.submit(self._sync)

    def _sync(self) -> None:
        want = {b.port: srv for b in self.store.bindings if b.enabled and (srv := self.store.resolve(b))}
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

    # --- пинг ---

    def ping(self, servers: list[Server]) -> None:
        ok, msg = self.xray_ok()
        if not ok:
            self.emit("error", msg)
            return
        self.pings.check(servers, self.store.settings.xray_path, self.store.settings.probe_url)

    def ping_binding(self, binding_id: str) -> None:
        b = self.store.binding(binding_id)
        srv = self.store.resolve(b) if b else None
        if b and srv and self.ports.up(b.port):
            self.pings.check_port(srv.id, b.port, self.store.settings.probe_url)

    # --- маршрутизация по приложениям ---

    def _rule_target(self, rule: Rule) -> int | str:
        """Куда правило отправляет трафик сейчас: локальный порт, DIRECT или BLOCK."""
        if rule.action != PORT:
            return rule.action
        b = self.store.binding(rule.port_id)
        return b.port if b and self.ports.up(b.port) else rule.on_port_down

    def _resync_routing(self) -> None:
        self._ops.submit(self._sync_routing)

    def _sync_routing(self) -> None:
        """В пуле _ops: цели правил зависят от набора поднятых портов."""
        routes = [singconf.Route(self._rule_target(r), r.processes, r.domains, r.ip_cidr, r.ports)
                  for r in self.store.rules if r.enabled]
        self.tun.update(self.store.settings, routes)

    def set_routing(self, on: bool) -> None:
        """Включение переключателем снова разрешает запрос UAC, если прежний был отклонён."""
        if on:
            self.tun.allow_uac()
        self.store.settings.routing_enabled = on
        self.store.save()
        self.emit("tun")
        self._resync_routing()

    def set_default_action(self, action: str) -> None:
        self.store.settings.default_action = action
        self.store.save()
        self._resync_routing()

    def check_rule(self, rule: Rule) -> str:
        """'' или текст ошибки."""
        try:
            singconf.port_items(rule.ports)
            singconf.check_cidr(rule.ip_cidr)
        except ValueError as e:
            return str(e)
        if rule.action == PORT and not self.store.binding(rule.port_id):
            return "выберите порт"
        return ""

    def save_rule(self, rule: Rule) -> None:
        self.store.put_rule(rule)
        self._rules_changed()

    def duplicate_rule(self, rule_id: str) -> Rule | None:
        if copy := self.store.duplicate_rule(rule_id):
            self._rules_changed()
        return copy

    def remove_rule(self, rule_id: str) -> None:
        self.store.remove_rule(rule_id)
        self._rules_changed()

    def move_rule(self, rule_id: str, delta: int) -> None:
        if self.store.move_rule(rule_id, delta):
            self._rules_changed()

    def set_rule_enabled(self, rule_id: str, on: bool) -> None:
        if r := self.store.rule(rule_id):
            r.enabled = on
            self._rules_changed()

    def _rules_changed(self) -> None:
        self.store.save()
        self.emit("rules")
        self._resync_routing()

    # --- соединения (Clash API) ---

    def poll_connections(self) -> None:
        self.conns.poll(self.tun.api)

    def close_connections(self, ids: list[str] | None = None) -> None:
        """Разорвать соединения по id; None — все."""
        self.conns.close(self.tun.api, ids)

    def shutdown(self) -> None:
        """Задачи пулов отменяются до остановки процессов, чтобы ожидающая задача не запустила их снова."""
        self.store.save()
        for part in (self._ops, self._loader, self.pings, self.conns):
            part.shutdown()
        self.tun.close()
        self.ports.stop()
