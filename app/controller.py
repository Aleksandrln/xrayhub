"""Логика приложения между хранилищем, ядрами и GUI.

Controller — оркестр: меняет store по действиям GUI и раздаёт работу службам (ports, tun, pings, conns,
загрузка подписок). У каждой службы свой пул потоков (common.threads.ThreadPool); GUI получает события из
self.events (queue) и читает состояние служб из своего потока.
"""
from __future__ import annotations

import copy
import queue
from dataclasses import dataclass, replace
from pathlib import PureWindowsPath
from typing import Protocol

from common import loopback
from common.parser.models import Server
from common.runtime import exes
from common.threads import ThreadPool
from engine import singconf
from engine.probe import Pings
from .services.conns import Connections
from .services.loader import Loader
from .services.ports import Ports
from .services.tun import Tun
from .state.models import AUTO_GROUP, CORE_SETTINGS, GROUP, MANUAL_GROUP, Group, Ref, Rule, Settings, Subscription, View
from .state.store import MANUAL, Store


_MIN_PORT = 1024


@dataclass(frozen=True)
class FreeChange:
    """Клик по серверу заменил свободный сервер группы: прежнее состояние для «Вернуть»."""
    group_id: str
    free: Ref | None
    working: str
    enabled: bool
    old_name: str
    new_name: str


@dataclass(frozen=True)
class AutoChange:
    """Смена сервера автогруппы, перенос приложений или удаление правила приложения: прежнее состояние для
    «Вернуть». groups — (место в списке групп, копия) затронутых автогрупп, targets — (id правила, action,
    group_id) приложений, removed — (место, правило) удалённых правил."""
    groups: tuple[tuple[int, Group], ...]
    targets: tuple[tuple[str, str, str], ...]
    removed: tuple[tuple[int, Rule], ...] = ()


class Emit(Protocol):
    """Событие для GUI: kind — ключ MainWindow._events, args — его аргументы. Службы получают Controller.emit
    и импортируют этот тип под TYPE_CHECKING: контроллер сам импортирует службы."""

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
        self.tun = Tun(s, store.singbox_config, self.emit)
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

    def refresh(self, sub_id: str) -> None:
        if sub := self.store.subscription(sub_id):
            self._loader.refresh(sub)

    def refresh_all(self) -> None:
        for s in self.store.subscriptions:
            self.refresh(s.id)

    def remove_manual_server(self, server_id: str) -> None:
        self.store.servers[MANUAL] = [s for s in self.store.servers[MANUAL] if s.id != server_id]
        self.store.save()
        self.emit("sub", MANUAL)
        self.emit("groups")
        self.sync()

    # --- группы ---

    def add_group(self, name: str) -> Group:
        """Пустая обычная группа без порта; она становится выбранной."""
        g = Group(self.store.unique_name(name.strip() or "Группа"))
        self.store.groups.append(g)
        self.store.selected = g.id
        self._groups_changed()
        return g

    def new_group(self, server: Server) -> Group:
        """Группа с сервером в свободном слоте, со свободным портом, включённая и выбранная."""
        g = Group(self.store.unique_name(server.name), free=self.store.ref(server), working=server.id,
                  port=self.free_port(), enabled=True)
        self.store.groups.append(g)
        self.store.selected = g.id
        self._groups_changed()
        return g

    def connect(self, server: Server) -> FreeChange | None:
        """Клик по серверу в общем списке: он рабочий в выбранной обычной группе (закреплённый остаётся на месте,
        остальные ставятся в свободный слот вместо прежнего), порт группы включается. Обычных групп нет —
        новая группа, есть, но ни одна не выбрана — ничего. FreeChange — замена прежнего свободного, её можно
        отменить (revert_free)."""
        g = self.store.selected_group()
        if not g:
            if not self.store.manual_groups():
                self.new_group(server)
            return None
        change = None
        if ref := self.store.ref_of(g, server):
            g.working = ref.server_id
        else:
            if g.free:
                change = FreeChange(g.id, g.free, g.working, g.enabled, g.free.name, server.name)
            g.free, g.working = self.store.ref(server), server.id
        self.store.selected = g.id
        g.enabled = bool(g.port)
        self._groups_changed()
        return change

    def revert_free(self, change: FreeChange) -> None:
        """«Вернуть»: прежние свободный, рабочий сервер и включение."""
        if (g := self.store.group(change.group_id)) and not g.auto:
            g.free, g.working, g.enabled = change.free, change.working, change.enabled
            self._groups_changed()

    def pick(self, group_id: str, server_id: str) -> None:
        """Клик по серверу в карточке: он рабочий, порт группы включается."""
        g = self.store.group(group_id)
        if g and any(r.server_id == server_id for r in g.refs):
            g.working = server_id
            g.enabled = bool(g.port)
            self._groups_changed()

    def pin(self, group_id: str) -> None:
        """Свободный — в конец закреплённых, слот пустеет, рабочий не меняется."""
        g = self.store.group(group_id)
        if g and g.free:
            g.pinned.append(g.free)
            g.free = None
            self._groups_changed()

    def unpin(self, group_id: str, server_id: str) -> None:
        """Открепить: рабочий становится свободным (прежний свободный уходит), не рабочий уходит из группы."""
        g = self.store.group(group_id)
        ref = next((r for r in g.pinned if r.server_id == server_id), None) if g and not g.auto else None
        if not ref:
            return
        g.pinned.remove(ref)
        if g.working == server_id:
            g.free = ref
        self._groups_changed()

    def remove_from_group(self, group_id: str, server_id: str) -> None:
        """«Убрать из группы»: ушёл рабочий — рабочим становится первый закреплённый, иначе свободный."""
        g = self.store.group(group_id)
        if g and not g.auto and (ref := next((r for r in g.refs if r.server_id == server_id), None)):
            self.store.drop_ref(g, ref)
            self._groups_changed()

    def add_pinned(self, group_id: str, server: Server) -> None:
        """«Добавить сервер»: в конец закреплённых (свободный закрепляется); у группы без рабочего — рабочий."""
        g = self.store.group(group_id)
        if not g or g.auto:
            return
        if ref := self.store.ref_of(g, server):
            if ref is g.free:
                self.pin(group_id)
            return
        g.pinned.append(self.store.ref(server))
        g.working = g.working or server.id
        self._groups_changed()

    def rename_group(self, group_id: str, name: str) -> str:
        """Имя обычной группы. '' или текст ошибки: пустое имя и имя другой группы не принимаются."""
        g = self.store.group(group_id)
        name = name.strip()
        if not g:
            return ""
        if not name:
            return "введите название"
        if any(x.name == name for x in self.store.manual_groups() if x is not g):
            return f"группа «{name}» уже есть"
        g.name = name
        self._groups_changed()
        return ""

    def _check_port(self, g: Group, port: int) -> str:
        if not port:
            return ""
        if not _MIN_PORT <= port <= 65535:
            return f"порт должен быть от {_MIN_PORT} до 65535"
        if other := next((x for x in self.store.groups if x.port == port and x is not g), None):
            return f"порт {port} уже у группы «{other.name}»"
        return ""

    def free_port(self) -> int:
        """Следующий за наибольшим портом групп (не меньше settings.first_port), не занятый другими программами.
        Порт автогруппы назначается так же."""
        port = max([self.store.settings.first_port - 1] + [g.port for g in self.store.groups]) + 1
        while not loopback.port_free(port):
            port += 1
        return port

    def select_group(self, group_id: str) -> None:
        """Обычная группа, в которую клик по серверу ставит его свободным; '' — снять выбор."""
        g = self.store.group(group_id)
        if not group_id or g and not g.auto:
            self.store.selected = group_id
            self.store.save()

    def remove_group(self, group_id: str) -> None:
        """Приложения группы переходят в «Все остальные»: их правила удаляются. Вместо выбранной выбирается
        первая оставшаяся обычная группа."""
        if g := self.store.group(group_id):
            gone = {r.id for r in self.store.rules_of(g)}
            self.store.rules = [r for r in self.store.rules if r.id not in gone]
            self.store.remove_group(group_id)
            if self.store.selected == group_id:
                self.store.selected = next((x.id for x in self.store.manual_groups()), "")
            self.emit("rules")
            self._groups_changed()

    def set_group_enabled(self, group_id: str, on: bool) -> None:
        """Включение группы без порта назначает ей свободный порт. Без рабочего сервера не включается."""
        g = self.store.group(group_id)
        if not g:
            return
        on = on and self.store.resolve(g) is not None
        if on and not g.port:
            g.port = self.free_port()
        g.enabled = on
        self._groups_changed()

    def set_port(self, group_id: str, port: int) -> str:
        """Порт группы из её карточки или строки автогруппы; включённая группа переходит на него. Новый порт
        автогруппы делает её обычной группой. '' или текст ошибки."""
        g = self.store.group(group_id)
        if not g:
            return ""
        if err := self._check_port(g, port or -1):
            return err
        if g.auto:
            self._promote(g)
        g.port = port
        self._groups_changed()
        return ""

    def make_group(self, group_id: str) -> None:
        """«Сделать группой»: автогруппа становится обычной и выбранной, порт и приложения остаются."""
        if (g := self.store.group(group_id)) and g.auto:
            self._promote(g)
            self.store.selected = g.id
            self._groups_changed()

    def _promote(self, g: Group) -> None:
        g.kind, g.name, g.free = MANUAL_GROUP, self.store.unique_name(g.name), None

    def demote(self, group_id: str, port: int) -> None:
        """Отмена make_group и set_port автогруппы: снова автогруппа с прежним портом."""
        g = self.store.group(group_id)
        if not g or g.auto or len(g.pinned) != 1 or g.free:
            return
        srv = self.store.find(g.pinned[0])
        g.kind, g.name = AUTO_GROUP, srv.name if srv else g.pinned[0].name
        g.port = port
        self._absorb_twins(g)
        self.emit("rules")
        self._groups_changed()

    def _absorb_twins(self, g: Group) -> None:
        """Приложения других автогрупп сервера g переходят в g, те удаляются: на сервер — одна автогруппа."""
        if not (srv := self.store.find(g.pinned[0])):
            return
        for twin in self.store.auto_groups_of(srv):
            if twin is not g:
                for r in self.store.rules_of(twin):
                    r.group_id = g.id
                self.store.remove_group(twin.id)

    def set_auto_server(self, group_id: str, server: Server) -> AutoChange | None:
        """Сервер автогруппы для всех её приложений; порт и включение остаются. У нового сервера уже есть
        автогруппа — приложения переходят в неё, эта удаляется, её порт освобождается. None — сервер тот же."""
        g = self.store.group(group_id)
        cur = self.store.resolve(g) if g and g.auto else None
        if not g or not g.auto or cur and (cur.source, cur.id) == (server.source, server.id):
            return None
        change = self._auto_change(g)
        if twin := self.store.auto_group(server):
            for r in self.store.rules_of(g):
                r.group_id = twin.id
            self.store.remove_group(g.id)
        else:
            g.pinned, g.working, g.name = [self.store.ref(server)], server.id, server.name
        self._rules_changed()
        return change

    def remove_app(self, rule_id: str) -> AutoChange | None:
        """«Убрать правило» приложения автогруппы: оно идёт через «Все остальные». Последнее приложение ушло —
        автогруппа удаляется; «Вернуть» восстанавливает и её."""
        r = self.store.rule(rule_id)
        g = self.store.group(r.group_id) if r and r.action == GROUP else None
        if not g or not g.auto:
            return None
        change = replace(self._auto_change(g), removed=((self.store.rules.index(r), r),))
        self.store.remove_rule(rule_id)
        self._rules_changed()
        return change

    def move_apps(self, rule_ids: list[str], group_id: str) -> AutoChange | None:
        """Перенос приложений (правил) в группу или автогруппу: её сервер, порт и включение не меняются,
        приложения, уже стоящие в ней, пропускаются, опустевшие автогруппы удаляются. Один перенос — одно
        применение конфига. None — переносить нечего."""
        rules = [r for i in rule_ids if (r := self.store.rule(i)) and (r.action, r.group_id) != (GROUP, group_id)]
        if not self.store.group(group_id) or not rules:
            return None
        change = self._rules_change(rules)
        for r in rules:
            r.action, r.group_id = GROUP, group_id
        self._rules_changed()
        return change

    def move_to_server(self, rule_ids: list[str], server: Server) -> AutoChange | None:
        """«Другой сервер…»: приложения — в автогруппу сервера; её нет — создаётся со свободным портом
        и включается. Остальные приложения прежних групп остаются на месте."""
        g = self.store.auto_group(server)
        if not g and any(self.store.rule(i) for i in rule_ids):
            g = Group(server.name, [self.store.ref(server)], working=server.id, port=self.free_port(),
                      enabled=True, kind=AUTO_GROUP)
            self.store.groups.append(g)
        return self.move_apps(rule_ids, g.id) if g else None

    def _auto_change(self, g: Group) -> AutoChange:
        return AutoChange(((self.store.groups.index(g), copy.deepcopy(g)),),
                          tuple((r.id, r.action, r.group_id) for r in self.store.rules_of(g)))

    def _rules_change(self, rules: list[Rule]) -> AutoChange:
        """Цели правил и копии автогрупп, из которых они уходят: опустевшие удалятся."""
        sources = {r.group_id for r in rules if r.action == GROUP}
        return AutoChange(tuple((i, copy.deepcopy(g)) for i, g in enumerate(self.store.groups)
                                if g.auto and g.id in sources),
                          tuple((r.id, r.action, r.group_id) for r in rules))

    def revert_auto(self, change: AutoChange) -> list[tuple[Group, int]]:
        """«Вернуть»: приложения и удалённые правила — на прежние места, у автогрупп — прежний сервер; удалённая
        автогруппа возвращается с прежним портом, если он свободен, иначе с новым. Возвращает (автогруппа,
        прежний порт) тех, чей порт сменился."""
        if any((g := self.store.group(old.id)) and not g.auto for _, old in change.groups):
            return []
        for rule_id, action, group_id in change.targets:
            if r := self.store.rule(rule_id):
                r.action, r.group_id = action, group_id
        for i, rule in change.removed:
            if not self.store.rule(rule.id):
                self.store.rules.insert(min(i, len(self.store.rules)), rule)
        self._drop_empty_autos()  # автогруппа, созданная переносом, освобождает порт до возврата прежних
        restored, moved = [], []
        for i, old in change.groups:
            if g := self.store.group(old.id):
                g.pinned, g.working, g.name = copy.deepcopy(old.pinned), old.working, old.name
            else:
                g = copy.deepcopy(old)
                if not self._port_reusable(g.port):
                    moved.append((g, g.port))
                    g.port = self.free_port()
                self.store.groups.insert(min(i, len(self.store.groups)), g)
            restored.append(g)
        for g in restored:
            if self.store.group(g.id):
                self._absorb_twins(g)
        self._rules_changed()
        return moved

    def _port_reusable(self, port: int) -> bool:
        """Порт удалённой группы: не у другой группы и не занят другой программой (ядро может ещё держать его)."""
        return (not any(g.port == port for g in self.store.groups)
                and (loopback.port_free(port) or self.ports.up(port)))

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

    def fastest(self, group_id: str) -> None:
        """«Выбрать самый быстрый»: пинг всех серверов группы, по его окончании — событие fastest
        (GUI вызывает choose_fastest в своём потоке)."""
        if not (g := self.store.group(group_id)):
            return
        ok, msg = self.xray_ok()
        if not ok:
            self.emit("error", msg)
            return
        s = self.store.settings
        self.pings.check(self.store.servers_of(g), s.xray_path, s.probe_url, lambda: self.emit("fastest", group_id))

    def choose_fastest(self, group_id: str) -> None:
        """Рабочим становится сервер группы с наименьшим пингом среди ответивших; таких нет — рабочий прежний."""
        if not (g := self.store.group(group_id)):
            return
        ms = self.pings.ms
        alive = [(ms[s.id], s) for s in self.store.servers_of(g)
                 if isinstance(ms.get(s.id), int) and ms[s.id] >= 0]
        if not alive:
            self.emit("error", "Нет доступных серверов")
            return
        delay, best = min(alive, key=lambda x: x[0])
        g.working = best.id
        self._groups_changed()
        self.emit("info", f"Рабочий: {best.name} · {delay} мс")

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

    def route_to_group(self, rule_id: str, group_id: str) -> None:
        if (r := self.store.rule(rule_id)) and self.store.group(group_id):
            r.action, r.group_id = GROUP, group_id
            self._rules_changed()

    def route_direct(self, rule_id: str, action: str) -> None:
        """DIRECT или BLOCK."""
        if r := self.store.rule(rule_id):
            r.action, r.group_id = action, ""
            self._rules_changed()

    def app_rule(self, exe: str) -> Rule | None:
        """Первое правило, под которое подходит приложение exe (имя или путь в списке приложений правила)."""
        exe = exe.lower()
        return next((r for r in self.store.rules
                     if any(PureWindowsPath(p).name.lower() == exe for p in r.processes)), None)

    def add_app(self, group_id: str, exe: str) -> Rule | None:
        """«+ Приложение»: правило exe → группа. Своё правило у приложения уже есть — оно перенаправляется; exe —
        одно из приложений общего правила или условий у него больше — новое правило ставится перед ним, иначе
        в конец. Возвращает правило приложения."""
        if not self.store.group(group_id):
            return None
        old = self.app_rule(exe)
        if old and len(old.processes) == 1 and not (old.domains or old.ip_cidr or old.ports):
            rule = old
        else:
            rule = Rule(processes=[exe])
            self.store.rules.insert(self.store.rules.index(old) if old else len(self.store.rules), rule)
        rule.action, rule.group_id, rule.enabled = GROUP, group_id, True
        self._rules_changed()
        return rule

    def _rules_changed(self) -> None:
        self._drop_empty_autos()
        self.emit("rules")
        self._groups_changed()

    def _drop_empty_autos(self) -> None:
        """Автогруппа без приложений удаляется, её порт освобождается."""
        for g in self.store.auto_groups():
            if not self.store.rules_of(g):
                self.store.remove_group(g.id)

    # --- соединения (Clash API) ---

    def poll_connections(self) -> None:
        self.conns.poll(self.tun.api)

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
