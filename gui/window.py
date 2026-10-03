"""Главное окно: разметка Slint, навигация, строка состояния, события контроллера, тосты, меню, трей."""
from __future__ import annotations

import queue
import sys
import threading
import traceback
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import slint

from app.controller import Controller
from common import winapi
from .dialogs import Dialogs
from .kit import ui
from .kit.flags import flag
from .kit.menu import Item, Label, MenuHead, MenuItem, icon
from .kit.texts import T
from .kit.theme import GREEN, RED, plain
from .pages.connections import ConnectionsPage
from .pages.groups import GroupsPanel
from .pages.log import LogPage
from .pages.rules import RulesPage
from .pages.servers import ServersPage
from .pages.settings import SettingsPage
from .present import core_status, tun_status

_UI = Path(__file__).resolve().parent / "ui" / "app.slint"
_POLL = timedelta(milliseconds=100)
_TOAST = timedelta(seconds=6)
# Высоты меню (app.slint): пункт, пункт со второй строкой, разделитель, пояснение, заголовок раздела, заголовок,
# шапка с разделителем, поле поиска, отступы рамки.
_ITEM_H, _TALL_H, _SEP_H, _NOTE_H, _LABEL_H, _TITLE_H, _HEAD_H, _SEARCH_H, _PAD_H = 30, 42, 9, 62, 24, 26, 57, 38, 10


class MainWindow:
    def __init__(self, ctrl: Controller) -> None:
        self.ctrl = ctrl
        self.tray = None
        self.ui = ui.load(_UI).MainWindow()
        self.visible = False
        self._quitting = False
        self._sys_stats: dict = {}
        self._version = ""
        self._tray_tip = ""
        self._menu_actions: dict[str, tuple[str, Callable | list]] = {}
        self._menu_search: Callable[[str], list[MenuItem]] | None = None
        self._calls: queue.Queue[tuple[Callable, object]] = queue.Queue()  # результаты фоновых действий окна
        self._toast_timer = slint.Timer()
        self._toast_action: Callable[[], None] | None = None
        # Обработчики событий только ставят обновления в очередь: сотня пингов за такт — одна перерисовка.
        self._redraw = ui.Batch(self._report)
        self._events = {
            "subs": self._on_subs, "sub": self._on_sub, "groups": self._on_groups,
            "ping": self._on_ping, "stats": self._on_stats, "core": self._on_core, "log": self._on_log,
            "error": self._on_error, "info": self._on_info, "busy": self._on_busy, "tray": self._on_tray,
            "rules": self._on_rules, "tun": self._on_tun, "conns": self._on_conns, "fastest": self._on_fastest,
        }
        self.dialogs = Dialogs(self)
        self.servers = ServersPage(self)
        self.groups = GroupsPanel(self)
        self._rules = RulesPage(self)
        self._conns = ConnectionsPage(self)
        self._log = LogPage(self)
        SettingsPage(self)
        self.bind(self.ui.Status, nav=self._on_nav, restart_core=self._on_restart_core,
                  routing_changed=self.on_set_routing, toast_act=self._on_toast_act)
        self.bind(self.ui.Menu, picked=self._on_menu_picked, searched=self._on_menu_searched)
        self.servers.rebuild()
        self.groups.refresh()
        self._rules.refresh()
        self._show_tun()
        self._poll = slint.Timer()
        self._poll.start(slint.TimerMode.Repeated, _POLL, self._on_poll)
        slint.Timer.single_shot(timedelta(milliseconds=300), self._on_startup)

    # --- общее для страниц ---

    def bind(self, target, **handlers: Callable) -> None:
        """Колбэки глобала или компонента Slint. Исключение обработчика → лог и тост, а не только stderr."""
        for name, handler in handlers.items():
            setattr(target, name, self._guard(handler))

    def _guard(self, handler: Callable) -> Callable:
        def call(*args):
            try:
                return handler(*args)
            except Exception as e:  # noqa: BLE001 — сбой обработчика не должен ронять приложение
                self._report(e)
        return call

    def _report(self, e: BaseException) -> None:
        """Исключение в обработчике → лог и тост (под pythonw stderr нет)."""
        text = "".join(traceback.format_exception(e))
        if sys.stderr:
            sys.stderr.write(text)
        try:
            self._log.append(T.app.log_crash + text.rstrip())
            self.toast(T.app.crash.format(error=f"{type(e).__name__}: {e}"))
        except Exception:  # noqa: BLE001 — окно уже разрушено
            pass

    def later(self, func: Callable, *args: object) -> None:
        """Обновление интерфейса в конце такта опроса; одинаковые вызовы схлопываются."""
        self._redraw.add(func, *args)

    def toast(self, text: str, tone: str = RED, action: tuple[str, Callable[[], None]] | None = None) -> None:
        """action — (подпись, действие) кнопки тоста: «Вернуть», «Отменить»."""
        self._toast_action = action[1] if action else None
        self.ui.Status.toast_tone = tone
        self.ui.Status.toast_action = action[0] if action else ""
        self.ui.Status.toast = text
        self._toast_timer.start(slint.TimerMode.SingleShot, _TOAST, self._on_toast_timeout)

    def menu(self, items: list[MenuItem], title: str = "", head: MenuHead | None = None,
             search: Callable[[str], list[MenuItem]] | None = None) -> None:
        """Меню у точки Anchor (кнопка или правый клик, которые его открыли). head — шапка вместо title.
        search — поле поиска над пунктами: по введённому тексту даёт новые пункты; высота меню — по пунктам
        без поиска."""
        entries = self._entries(items)
        if not entries:
            return
        self._menu_search = search
        m = self.ui.Menu
        m.title = title
        m.head_name, m.head_status, m.head_tone, m.head_detail = \
            (head.name, head.status, head.tone, head.detail) if head else ("", "", "", "")
        m.search, m.query = search is not None, ""
        m.height = (sum(_SEP_H if e["separator"] else _NOTE_H if e["note"] else _LABEL_H if e["label"]
                        else _TALL_H if e["detail"] else _ITEM_H for e in entries)
                    + (_HEAD_H if head else _TITLE_H if title else 0) + (_SEARCH_H if search else 0) + _PAD_H)
        m.items = slint.ListModel(entries)
        self.ui.open_menu()

    def _entries(self, items: list[MenuItem]) -> list[dict]:
        """Строки MenuEntry; действия пунктов — в _menu_actions по id строки."""
        self._menu_actions = {}
        entries: list[dict] = []
        blank = {"text": "", "id": "", "separator": False, "submenu": False, "panel": False, "checked": False,
                 "note": False, "label": False, "icon": icon(""), "has_icon": False, "hint": "", "danger": False,
                 "mono": False, "flag": flag(""), "has_flag": False, "dot": "", "detail": "", "right": "",
                 "right_tone": ""}
        for item in items:
            if item == "-":
                if entries and not entries[-1]["separator"]:
                    entries.append(blank | {"separator": True})
                continue
            if item and isinstance(item, tuple) and len(item) == 1:
                entries.append(blank | {"text": item[0], "note": True})
                continue
            if isinstance(item, Label):
                entries.append(blank | {"text": item.text, "label": True})
                continue
            if not item:
                continue
            if isinstance(item, tuple):
                text, action, *mark = item
                item = Item(text, action, checked=bool(mark and mark[0]))
            if isinstance(item.action, list) and not item.action:
                continue
            key = str(len(self._menu_actions))
            self._menu_actions[key] = (item.text, item.action)
            entries.append(blank | {"text": item.text, "id": key, "checked": item.checked, "hint": item.hint,
                                    "submenu": item.panel or isinstance(item.action, list), "panel": item.panel,
                                    "icon": icon(item.icon), "has_icon": bool(item.icon), "danger": item.danger,
                                    "mono": item.mono, "flag": flag(item.flag), "has_flag": bool(item.flag),
                                    "dot": item.dot, "detail": item.detail, "right": item.right,
                                    "right_tone": item.right_tone})
        while entries and entries[-1]["separator"]:
            entries.pop()
        return entries

    def confirm(self, title: str, text: str, on_yes: Callable[[], None]) -> None:
        self.dialogs.confirm(title, text, on_yes)

    def pick_file(self, title: str, filters: list[tuple[str, str]], on_pick: Callable[[str], None]) -> None:
        """Системный диалог выбора файла в отдельном потоке: окно Slint продолжает отрисовку.
        on_pick получает путь в потоке интерфейса; отмена — не вызывается."""
        threading.Thread(target=self._pick_file, args=(title, filters, on_pick), name="pick", daemon=True).start()

    def _pick_file(self, title: str, filters: list[tuple[str, str]], on_pick: Callable[[str], None]) -> None:
        if path := winapi.pick_file(title, filters):
            self._calls.put((on_pick, path))

    def check_xray(self) -> tuple[bool, str]:
        """Проверка xray; версия идёт в строку состояния ядра."""
        ok, msg = self.ctrl.xray_ok()
        self._version = msg if ok else ""
        self._update_core()
        return ok, msg

    def _update_core(self) -> None:
        text, tone = core_status(self.ctrl, self._sys_stats, self._version)
        self.ui.Status.core_tone = tone
        self.ui.Status.core = " · ".join(text.splitlines())
        tip = T.app.tooltip.format(status=text.splitlines()[0])
        if self.tray and tip != self._tray_tip:
            self._tray_tip = tip
            self.tray.set_tooltip(tip)

    def attach_tray(self, tray) -> None:
        self.tray = tray

    def page(self) -> str:
        return self.ui.Status.page

    def _nav(self, key: str) -> None:
        self.ui.Status.page = key
        if key == "conns":
            self._conns.poll()

    def show_rules(self, group_id: str) -> None:
        """Страница «Правила» с правилами группы."""
        self._rules.show_group(group_id)
        self._nav("rules")

    # --- окно и цикл событий ---

    def show(self) -> None:
        self.ui.show()
        self.visible = True
        slint.Timer.single_shot(timedelta(milliseconds=50), self._on_shown)

    def run(self) -> None:
        """Цикл событий. Закрытие окна крестиком завершает цикл: с треем и «Закрывать в трей» окно остаётся
        скрытым, а цикл запускается снова; выход — из меню трея."""
        while True:
            slint.run_event_loop()
            if self._quitting or not (self.tray and self.ctrl.store.settings.close_to_tray):
                break
            self.visible = False

    def _quit(self) -> None:
        self._quitting = True
        if self.tray:
            self.tray.close()
        slint.quit_event_loop()

    # --- обработчики ---

    def _on_shown(self) -> None:
        winapi.style_windows()

    def _on_toast_timeout(self) -> None:
        self.ui.Status.toast = ""
        self._toast_action = None

    def _on_toast_act(self) -> None:
        action = self._toast_action
        self._on_toast_timeout()
        if action:
            action()

    def _on_nav(self, key: str) -> None:
        if key == "rules":
            self._rules.show_group("")
        self._nav(key)

    def _on_restart_core(self) -> None:
        self.ctrl.restart_core()

    def _on_menu_picked(self, key: str) -> None:
        if not (entry := self._menu_actions.get(key)):
            return
        text, action = entry
        if isinstance(action, list):
            # закрытие текущего меню ещё не обработано: вложенное открывается следующим тактом
            slint.Timer.single_shot(timedelta(0), lambda: self._on_submenu(action, text))
        else:
            action()

    def _on_submenu(self, items: list[MenuItem], title: str) -> None:
        self.menu(items, title)

    def _on_menu_searched(self, query: str) -> None:
        if self._menu_search:
            self.ui.Menu.items = slint.ListModel(self._entries(self._menu_search(query)))

    def on_copy(self, text: str) -> None:
        self.ui.copy_text(text)
        self.toast(T.app.copied, GREEN)

    def on_set_routing(self, on: bool) -> None:
        """Переключатель «Маршрутизация». Без прав администратора sing-box запросит их через UAC."""
        self.ctrl.set_routing(on)

    def _on_startup(self) -> None:
        ok, msg = self.check_xray()
        if not ok:
            self.toast(msg)
            self._nav("settings")
        self.ctrl.sync()

    # --- события контроллера ---

    def _on_poll(self) -> None:
        for _ in range(500):
            try:
                kind, *args = self.ctrl.events.get_nowait()
            except queue.Empty:
                break
            try:
                self._events[kind](*args)
            except Exception as e:  # noqa: BLE001 — опрос не должен останавливаться
                self._report(e)
        while not self._calls.empty():
            func, arg = self._calls.get_nowait()
            try:
                func(arg)
            except Exception as e:  # noqa: BLE001 — опрос не должен останавливаться
                self._report(e)
        self._redraw.flush()

    def _on_subs(self) -> None:
        self.later(self.servers.rebuild)

    def _on_sub(self, sub_id: str) -> None:
        self.later(self.servers.rebuild_section, sub_id)

    def _on_groups(self) -> None:
        self.later(self.servers.refresh_groups)
        self.later(self.groups.refresh)
        self.later(self._rules.refresh)

    def _on_rules(self) -> None:
        self.later(self._rules.refresh)

    def _on_conns(self) -> None:
        self.later(self._conns.show)
        self.later(self._rules.refresh)  # скорость приложений

    def _on_tun(self) -> None:
        self.later(self._show_tun)
        self.later(self._rules.refresh)

    def _show_tun(self) -> None:
        text, tone = tun_status(self.ctrl)
        self.ui.Status.routing = self.ctrl.store.settings.routing_enabled
        self.ui.Status.tun_tone = tone
        self.ui.Status.tun = f"{T.tun.routing}: " + " · ".join(text.splitlines())

    def _on_fastest(self, group_id: str) -> None:
        """Пинг «Выбрать самый быстрый» закончен."""
        self.ctrl.choose_fastest(group_id)

    def _on_ping(self, server_id: str) -> None:
        self.later(self.servers.update_ping, server_id)
        self.later(self.groups.refresh)

    def _on_stats(self, sys_stats: dict) -> None:
        self._sys_stats = sys_stats
        self.later(self.groups.refresh)
        self.later(self._update_core)

    def _on_core(self) -> None:
        self.later(self._update_core)
        self.later(self.servers.refresh_groups)
        self.later(self.groups.refresh)

    def _on_log(self, line: str) -> None:
        self._log.append(line)

    def _on_error(self, text: str) -> None:
        self.toast(plain(text))
        self._log.append(T.app.log_error + plain(text))

    def _on_info(self, text: str) -> None:
        self.toast(plain(text), GREEN)
        self._log.append(plain(text))

    def _on_busy(self, sub_id: str, busy: bool) -> None:
        self.servers.set_busy(sub_id, busy)

    def _on_tray(self, action: str | tuple) -> None:
        """Пункт меню трея (gui/tray.py). ("route", id правила, "group" | "action", значение) — куда перевести
        приложение."""
        if isinstance(action, tuple):
            _, rule_id, kind, value = action
            if kind == "group":
                self.ctrl.route_to_group(rule_id, value)
            else:
                self.ctrl.route_direct(rule_id, value)
        elif action == "show":
            self.show()
            slint.Timer.single_shot(timedelta(milliseconds=50), self._on_front)
        elif action == "start_all":
            self.ctrl.set_all(True)
        elif action == "stop_all":
            self.ctrl.set_all(False)
        elif action == "exit":
            self._quit()

    def _on_front(self) -> None:
        winapi.style_windows(front=True)
