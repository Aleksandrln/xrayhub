"""Логика приложения между хранилищем, ядрами и GUI.

Controller — оркестр: меняет store по действиям GUI и раздаёт работу частям (ports, tun, pings, conns,
загрузка подписок). У каждой части свой пул потоков (common.threads.ThreadPool); GUI получает события из
self.events (queue) и читает состояние частей из своего потока.
"""
from __future__ import annotations

import queue
from dataclasses import replace
from typing import Protocol

from common import loopback
from common.parser.models import Server
from common.parser.parse import parse_text, subscription_url
from common.runtime import exes
from common.threads import ThreadPool
from engine import singconf
from engine.probe import Pings
from .conns import Connections
from .models import CORE_SETTINGS, GROUP, Group, Member, Rule, Settings, Subscription, View
from .ports import Ports
from .store import MANUAL, MANUAL_NAME, Store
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
        self.emit("groups")  # адрес прослушивания в карточках групп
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
        self.emit("subs")
        self.refresh(sub.id)

    def update_subscription(self, sub: Subscription) -> None:
        """Заменить подписку с тем же id. Время загрузки остаётся прежним: загрузка могла закончиться,
        пока был открыт диалог."""
        if old := self.store.subscription(sub.id):
            sub.updated = old.updated
        self.store.subscriptions = [sub if s.id == sub.id else s for s in self.store.subscriptions]
        self.store.save()
        self.emit("subs")
        self.emit("groups")
        self.refresh(sub.id)

    def remove_subscription(self, sub_id: str) -> None:
        self.store.remove_subscription(sub_id)
        self.store.save()
        self.emit("subs")
        self._groups_changed()

    def set_collapsed(self, section_id: str, on: bool) -> None:
        """section_id — id подписки или «группировка:ключ» раздела списка серверов."""
        (self.store.collapsed.add if on else self.store.collapsed.discard)(section_id)
        self.store.save()

    def set_view(self, **changes: object) -> View:
        """Поля вида окна (models.View) → state.json."""
        self.store.view = replace(self.store.view, **changes)
        self.store.save()
        return self.store.view

    def set_expanded(self, group_id: str, on: bool) -> None:
        """Список участников группы в её карточке раскрыт или свёрнут."""
        ids = [i for i in self.store.view.expanded if i != group_id]
        self.set_view(expanded=ids + [group_id] if on else ids)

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
        self.emit("subs")
        self.emit("groups")
        if errors:
            self.emit("error", "Не распознано: " + "; ".join(errors[:3]))
        return len(new) + len(urls)

    def remove_manual_server(self, server_id: str) -> None:
        self.store.servers[MANUAL] = [s for s in self.store.servers[MANUAL] if s.id != server_id]
        self.store.save()
        self.emit("sub", MANUAL)
        self.emit("groups")
        self.sync()

    # --- группы ---

    def add_group(self, name: str, members: list[Member], server: Server | None = None,
                  start: bool = False) -> Group:
        """Новая группа; она становится выбранной. Рабочий сервер — server или первый сервер группы.
        start — со свободным портом и включённая (если есть сервер), иначе без порта."""
        g = Group(self.store.unique_name(name.strip() or "Группа"), members)
        self.store.groups.append(g)
        self.store.selected = g.id
        if server := server or next(iter(self.store.servers_of(g)), None):
            self.store.select(g, server)
            if start:
                g.port, g.enabled = self._free_port(), True
        self._groups_changed()
        return g

    def group_from(self, sub_id: str, server: Server | None = None) -> Group:
        """Группа из всей подписки (имя — имя подписки); server — выбранный сервер."""
        sub = self.store.subscription(sub_id)
        return self.add_group(sub.name if sub else MANUAL_NAME, [Member(sub_id)], server)

    def connect(self, server: Server) -> None:
        """Клик по серверу: он рабочий в группе своей подписки. Группы нет — она создаётся из всей подписки,
        с первым свободным портом, и включается."""
        if g := self.store.sub_group(server.source):
            self.store.selected = g.id
            self.choose(g.id, server)
            return
        sub = self.store.subscription(server.source)
        g = Group(self.store.unique_name(sub.name if sub else MANUAL_NAME), [Member(server.source)],
                  port=self._free_port(), enabled=True, sub_id=server.source)
        self.store.groups.append(g)
        self.store.selected = g.id
        self.store.select(g, server)
        self._groups_changed()

    def update_group(self, group_id: str, name: str, subs: list[str], port: int) -> str:
        """Имя, подписки, входящие целиком, и порт (0 — без порта: группа неактивна). '' или текст ошибки.
        Отдельные серверы подписок, вошедших целиком, не нужны."""
        g = self.store.group(group_id)
        if not g:
            return ""
        if err := self._check_port(g, port):
            return err
        if name.strip() and name.strip() != g.name:
            g.name = self.store.unique_name(name.strip())
        whole = {m.sub_id: m for m in g.members if not m.server_id}
        g.members = [whole.get(s) or Member(s) for s in subs] \
            + [m for m in g.members if m.server_id and m.sub_id not in subs]
        g.port = port
        g.enabled = g.enabled and bool(port)
        self._groups_changed()
        return ""

    def _check_port(self, g: Group, port: int) -> str:
        if not port:
            return ""
        if not 1 <= port <= 65535:
            return "порт должен быть от 1 до 65535"
        if other := next((x for x in self.store.groups if x.port == port and x is not g), None):
            return f"порт {port} уже у группы «{other.name}»"
        return ""

    def _free_port(self) -> int:
        """Первый порт с settings.first_port, не занятый группами и другими программами."""
        used = {g.port for g in self.store.groups}
        port = self.store.settings.first_port
        while port in used or not loopback.port_free(port):
            port += 1
        return port

    def select_group(self, group_id: str) -> None:
        """Группа, в которой клик по серверу делает его рабочим."""
        self.store.selected = group_id
        self.store.save()

    def remove_group(self, group_id: str) -> None:
        self.store.remove_group(group_id)
        self._groups_changed()

    def add_to_group(self, group_id: str, server: Server) -> None:
        """Добавить в группу один сервер (если его подписка не входит в неё целиком)."""
        g = self.store.group(group_id)
        if not g or any(s.id == server.id for s in self.store.servers_of(g)):
            return
        g.members.append(Member(server.source, server.id, server.name))
        if not g.server_id:
            self.store.select(g, server)
        self._groups_changed()

    def add_sub_to_group(self, group_id: str, sub_id: str) -> None:
        """Подписка входит в группу целиком; её серверы, добавленные отдельно, больше не нужны."""
        g = self.store.group(group_id)
        if not g or any(m.sub_id == sub_id and not m.server_id for m in g.members):
            return
        g.members = [m for m in g.members if m.sub_id != sub_id] + [Member(sub_id)]
        if not self.store.resolve(g) and (first := next(iter(self.store.servers_of(g)), None)):
            self.store.select(g, first)
        self._groups_changed()

    def remove_from_group(self, group_id: str, server: Server) -> None:
        """Убрать сервер, добавленный в группу отдельно."""
        g = self.store.group(group_id)
        if g and (m := self.store.member(g, server)):
            self.remove_member(group_id, m)

    def remove_member(self, group_id: str, m: Member) -> None:
        """Убрать участника: подписку целиком или один сервер. Ушёл рабочий сервер — рабочим становится первый
        из оставшихся."""
        g = self.store.group(group_id)
        if not g or m not in g.members:
            return
        g.members.remove(m)
        if not self.store.resolve(g) and (first := next(iter(self.store.servers_of(g)), None)):
            self.store.select(g, first)
        self._groups_changed()

    def choose(self, group_id: str, server: Server, start: bool = False) -> None:
        """Сервер становится рабочим в группе (добавляется, если его в ней нет); порт группы включается.
        start — группа без порта получает свободный порт (кнопка питания), иначе остаётся неактивной."""
        g = self.store.group(group_id)
        if not g:
            return
        if not any(s.id == server.id for s in self.store.servers_of(g)):
            g.members.append(Member(server.source, server.id, server.name))
        self.store.select(g, server)
        if start and not g.port:
            g.port = self._free_port()
        g.enabled = bool(g.port)
        self._groups_changed()

    def set_group_enabled(self, group_id: str, on: bool) -> None:
        """Включение группы без порта назначает ей свободный порт. Без выбранного сервера не включается."""
        g = self.store.group(group_id)
        if not g:
            return
        on = on and self.store.resolve(g) is not None
        if on and not g.port:
            g.port = self._free_port()
        g.enabled = on
        self._groups_changed()

    def set_all(self, on: bool) -> None:
        """Включить группы с портом и сервером или выключить все."""
        for g in self.store.groups:
            g.enabled = on and bool(g.port) and self.store.resolve(g) is not None
        self._groups_changed()

    def group_up(self, g: Group) -> bool:
        """Порт группы передан ядру и не занят другой программой: на него можно слать трафик."""
        return bool(g.port and g.enabled and self.ports.up(g.port))

    def _groups_changed(self) -> None:
        self.store.save()
        self.emit("groups")
        self.sync()

    # --- ядро ---

    def sync(self) -> None:
        """Привести ядро к желаемому состоянию: включённые группы → порты в xray, затем правила → sing-box."""
        self._ops.submit(self._sync)

    def _sync(self) -> None:
        want = {g.port: srv for g in self.store.groups if g.enabled and g.port and (srv := self.store.resolve(g))}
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

    def ping_group(self, g: Group) -> None:
        """Все серверы группы: рабочий — через её поднятый порт, остальные — временным xray."""
        srv = self.store.resolve(g)
        rest = self.store.servers_of(g)
        if srv and self.group_up(g):
            self.pings.check_port(srv.id, g.port, self.store.settings.probe_url)
            rest = [s for s in rest if s.id != srv.id]
        if rest:
            self.ping(rest)

    # --- маршрутизация по приложениям ---

    def _rule_target(self, rule: Rule) -> int | str:
        """Куда правило отправляет трафик сейчас: локальный порт, DIRECT или BLOCK."""
        if rule.action != GROUP:
            return rule.action
        g = self.store.group(rule.group_id)
        return g.port if g and self.group_up(g) else rule.on_port_down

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
        if rule.action == GROUP and not self.store.group(rule.group_id):
            return "выберите группу"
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
