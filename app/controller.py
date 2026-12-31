"""Логика приложения между хранилищем, ядрами и GUI.

Controller — оркестр: создаёт службы (ports, tun, routing, pings, conns, загрузка подписок) и команды GUI
по областям (subs, groups, apps, rules, probe, backup), приводит ядро и маршрутизацию к состоянию store. У каждой
службы свой пул потоков (common.threads.ThreadPool); GUI получает события из self.events (queue) и читает состояние
служб из своего потока.
"""
from __future__ import annotations

import queue
import time
from dataclasses import replace
from typing import TYPE_CHECKING, Protocol

from common.events import Event
from common.texts import T
from common.threads import ThreadPool
from engine import exes
from engine.status import State
from engine.xray.probe import Pings
from .actions.apps import Apps
from .actions.backup import Backup
from .actions.changes import Changes
from .actions.groups import Groups
from .actions.probe import Probe
from .actions.rules import Rules
from .actions.subs import Subscriptions
from .services.conns import Connections
from .services.loader import Loader
from .services.ports import Ports
from .services.routing import Routing
from .services.tun import Tun
from .services.updates import Updates
from .state.models import CORE_SETTINGS, Settings, View
from .state.store import Store

if TYPE_CHECKING:
    from contextlib import AbstractContextManager

    from common.runtime.guard import Guard
    from common.runtime.updater import Report

_SAVE_DELAY = 0.5   # с: изменения из интерфейса за это время — одной записью state.json


class PostEvent(Protocol):
    """Событие для GUI: kind — вид (common.events), args — его аргументы. Службы и команды получают
    Controller.post_event и импортируют этот тип под TYPE_CHECKING: контроллер сам импортирует их."""

    def __call__(self, kind: Event, /, *args: object) -> None: ...


class Controller:
    def __init__(self, store: Store) -> None:
        self.store = store
        self.events: queue.Queue[tuple] = queue.Queue()
        s = store.settings
        if not s.xray_path:
            s.xray_path = exes.find_exe(exes.XRAY)
        self.ports = Ports(s, self.post_event, self._resync_routing)   # сбой ядра — по on_port_down, новый порт хаба
        self.tun = Tun(exes.find_exe(exes.ROUTER), store.singbox_config, self.post_event,
                       lambda: self.set_routing(False))
        self.routing = Routing(store, self.ports, self.tun)
        self.pings = Pings(self.post_event)
        self.conns = Connections(self.tun.ask, self.post_event)
        self._loader = Loader(store, self.post_event, self.sync, self._group_port)
        self.updates = Updates(store, self.post_event, self._group_port, self._block_network)
        self._ops = ThreadPool("ops", 1, self.post_event)   # порты, затем маршрутизация — строго по очереди
        self._saves = ThreadPool("save", 1, self.post_event)
        self._save_queued = False
        changes = Changes(store, self.post_event, self.sync, self._save_soon)
        self.subs = Subscriptions(store, changes, self._loader)
        self.groups = Groups(store, changes)
        self.apps = Apps(store, changes, self.ports)
        self.rules = Rules(store, changes)
        self.probe = Probe(store, changes, self.pings, self.ports)
        self.backup = Backup(store, changes, self.subs, self.update_settings)

    def post_event(self, kind: Event, *args: object) -> None:
        self.events.put((kind, *args))

    def _save_soon(self) -> None:
        """state.json — через _SAVE_DELAY в пуле save: щелчки подряд — одна запись, интерфейс её не ждёт."""
        if not self._save_queued:
            self._save_queued = True
            self._saves.submit(self._save_later)

    def _save_later(self) -> None:
        time.sleep(_SAVE_DELAY)
        self._save_queued = False
        self.store.save()

    def check_cores(self) -> tuple[bool, str, str]:
        """Запуск `version` ядер: (False, что не так с xray, "") или (True, «xray 26.11.9 · sing-box 1.14.2»,
        предупреждения: вместо старого xray работает встроенный, версия xray не из cores.toml, роутера нет или он
        не запускается)."""
        exe, problem = exes.usable_xray(self.store.settings.xray_path)
        ok, line = exes.check_xray(exe)
        if not ok:
            return False, line, ""
        versions = [f"{exes.XRAY} {exes.number(line)}"]
        notes = [T.xray.fallback.format(problem=problem) if problem else exes.untested(exes.XRAY, line)]
        ok, line = exes.check_router(self.tun.exe)
        if ok:
            versions.append(f"sing-box {exes.number(line)}")
        else:
            notes.append(line)
        return True, " · ".join(versions), " · ".join(n for n in notes if n)

    def xray_note(self) -> str:
        """Предупреждение под путём к xray в настройках: вместо него работает встроенный, не найден, не запускается,
        версия не проверялась; пусто — всё в порядке. Запускает `version`: не из потока GUI."""
        exe, problem = exes.usable_xray(self.store.settings.xray_path)
        if problem:
            return T.settings.xray_replaced.format(problem=problem)
        ok, line = exes.check_xray(exe)
        return exes.untested(exes.XRAY, line) if ok else line

    def xray_missing(self) -> str:
        """Что не так с путём к xray, без запуска; пусто — файл есть."""
        return exes.missing(self.store.settings.xray_path)

    def _group_port(self) -> AbstractContextManager[int] | None:
        """Порт работающей группы для запросов программы (Ports.open): выбранной, иначе первой; None — ни одной."""
        groups = sorted(self.store.groups, key=lambda g: g.id != self.store.selected)
        return next((self.ports.open(g) for g in groups if self.ports.group_up(g)), None)

    def _block_network(self) -> Guard | None:
        return self.tun.block_network([self.ports.xray, self.tun.exe])

    def updated(self, report: Report) -> None:
        """Программу запустила консоль обновления, до sync: состояние TUN — ей. Маршрутизация включается: до обновления
        она работала, а выключить её мог отказ UAC при прошлом запуске из той же консоли."""
        self.tun.on_status = lambda s: report.send(s.state == State.RUNNING,
                                                   s.detail if s.state == State.FAILED else "")
        self.store.settings.routing_enabled = True

    # --- настройки и вид окна ---

    def update_settings(self, new: Settings) -> None:
        """Сохранить настройки; изменения конфига ядра перезапускают его, роутер получает новый конфиг. Пустой путь
        к xray — встроенный."""
        if not new.xray_path:
            new = replace(new, xray_path=exes.find_exe(exes.XRAY))
        old, self.store.settings = self.store.settings, new
        self._save_soon()
        self.post_event(Event.GROUPS)  # адрес прослушивания в карточках групп
        if any(getattr(old, f) != getattr(new, f) for f in CORE_SETTINGS):
            self.restart_core()
        else:
            self.sync()  # адрес прослушивания и пароль — передние процессы портов

    def set_language(self, lang: str) -> None:
        """Settings.language → state.json; тексты меняет GUI."""
        self.store.settings = replace(self.store.settings, language=lang)
        self._save_soon()

    def set_collapsed(self, section_id: str, on: bool) -> None:
        """section_id — id подписки или «группировка:ключ» раздела списка серверов."""
        (self.store.collapsed.add if on else self.store.collapsed.discard)(section_id)
        self._save_soon()

    def set_view(self, **changes: object) -> View:
        """Поля вида окна (models.View) → state.json."""
        self.store.view = replace(self.store.view, **changes)
        self._save_soon()
        return self.store.view

    # --- ядро ---

    def sync(self) -> None:
        """Привести ядро к желаемому состоянию: включённые группы → серверы и порты в xray,
        правила → роутер sing-box."""
        self._ops.submit(self._sync)

    def _sync(self) -> None:
        """Группы и пользователи хаба уходят в xray одним применением (Routing.sync → Ports.push)."""
        want = [(g, srv) for g in self.store.groups if g.enabled and (srv := self.store.catalog.resolve(g))]
        s = self.store.settings
        self.ports.apply(want, s.listen, s.port_auth)
        try:
            self.routing.sync()
        finally:
            self.ports.push()  # маршрутизация не дошла до хаба — группы всё равно в ядро

    def restart_core(self) -> None:
        """Пересоздать ядро и передние процессы (при старте программы, после смены пути к xray, loglevel, адреса
        проверки)."""
        self._ops.submit(self._restart_core)

    def _restart_core(self) -> None:
        if problem := self.ports.restart(self.store.settings):
            self.post_event(Event.ERROR, T.xray.fallback.format(problem=problem))
        self._sync()

    # --- маршрутизация по приложениям ---

    def _resync_routing(self) -> None:
        self._ops.submit(self.routing.sync)

    def set_routing(self, on: bool) -> None:
        """Переключатель маршрутизации. Включение снова разрешает запрос UAC и уведомление о сбое (Tun.rearm)."""
        if on:
            self.tun.rearm()
        self.store.settings.routing_enabled = on
        self._save_soon()
        self.post_event(Event.TUN)
        self._resync_routing()

    # --- соединения роутера ---

    def poll_connections(self, cmdlines: bool = False) -> None:
        """cmdlines — читать строки запуска процессов (страница «Соединения»)."""
        self.conns.poll(self.tun.running, cmdlines)

    def disconnect(self, ids: list[int] | None = None) -> None:
        """Разорвать соединения по id; None — все."""
        self.conns.disconnect(ids)

    def close(self) -> None:
        """Задачи пулов отменяются до остановки процессов, чтобы ожидающая задача не запустила их снова.
        Отложенная запись state.json отменяется: состояние записывается сразу."""
        self._saves.close()
        self.store.save()
        for part in (self._ops, self._loader, self.pings, self.conns, self.updates):
            part.close()
        self.tun.close()
        self.ports.close()
