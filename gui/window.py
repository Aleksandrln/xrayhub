"""Главное окно: вкладки, строка состояния, события контроллера, трей."""
from __future__ import annotations

import queue
import sys
import tkinter as tk
import traceback
from tkinter import ttk

from app.controller import Controller
from .kit.texts import T
from .kit.widgets import edit_bindings, px, setup
from .pages.log import LogPage
from .pages.ports import PortsPanel
from .pages.settings import SettingsPage
from .pages.subscriptions import SubscriptionsView
from .present import core_status, plain


class MainWindow(tk.Tk):
    def __init__(self, ctrl: Controller) -> None:
        super().__init__()
        setup(self)
        self.ctrl = ctrl
        self.tray = None
        self._sys_stats: dict = {}
        self._version = ""
        self._events = {
            "groups": self._on_groups, "group": self._on_group, "bindings": self._on_bindings,
            "ping": self._on_ping, "stats": self._on_stats, "core": self._on_core, "log": self._on_log,
            "error": self._on_error, "info": self._on_info, "busy": self._on_busy, "tray": self._on_tray,
        }
        self._build()
        self._subs.rebuild()
        self.ports.rebuild()
        self.after(100, self._on_poll)
        self.after(300, self._on_startup)

    # --- построение ---

    def _build(self) -> None:
        self.title(T.app.name)
        self.geometry("%dx%d" % px(1280, 720))
        self.minsize(*px(960, 480))
        edit_bindings(self)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        status = ttk.Frame(self, relief="sunken")
        status.pack(side="bottom", fill="x")
        self._core_lbl = ttk.Label(status, text=T.core.stopped)
        self._core_lbl.pack(side="right", padx=px(6), pady=px(2))
        ttk.Separator(status, orient="vertical").pack(side="right", fill="y")
        self._msg_lbl = ttk.Label(status)
        self._msg_lbl.pack(side="left", fill="x", expand=True, padx=px(6), pady=px(2))

        self._tabs = ttk.Notebook(self)
        self._tabs.pack(fill="both", expand=True, padx=px(6), pady=px(6, 4))
        main = ttk.PanedWindow(self._tabs, orient="horizontal")
        self._subs = SubscriptionsView(main, self)
        self.ports = PortsPanel(main, self)
        main.add(self._subs, weight=3)
        main.add(self.ports, weight=2)
        self._log = LogPage(self._tabs)
        self._settings = SettingsPage(self._tabs, self)
        for page, text in ((main, T.nav.subs), (self._log, T.nav.log), (self._settings, T.nav.settings)):
            self._tabs.add(page, text=text, padding=px(6))

    # --- общее для страниц ---

    def message(self, text: str) -> None:
        """Сообщение в строке состояния."""
        self._msg_lbl.configure(text=text.replace("\n", " "))

    def check_xray(self) -> tuple[bool, str]:
        """Проверка xray; версия идёт в строку состояния ядра."""
        ok, msg = self.ctrl.xray_ok()
        self._version = msg if ok else ""
        self._update_core()
        return ok, msg

    def _update_core(self) -> None:
        text = core_status(self.ctrl, self._sys_stats, self._version)
        self._core_lbl.configure(text=text)
        if self.tray:
            self.tray.title = T.app.tooltip.format(status=text)[:127]  # предел подсказки Windows

    def attach_tray(self, tray) -> None:
        self.tray = tray

    def report_callback_exception(self, exc, val, tb) -> None:
        """Исключения в обработчиках Tk → лог и строка состояния (под pythonw stderr нет)."""
        text = "".join(traceback.format_exception(exc, val, tb))
        if sys.stderr:
            sys.stderr.write(text)
        try:
            self._log.append(T.app.log_crash + text.rstrip())
            self.message(T.app.crash.format(error=f"{exc.__name__}: {val}"))
        except Exception:  # noqa: BLE001 — окно уже разрушено
            pass

    def on_copy(self, text: str) -> None:
        self.clipboard_clear()
        self.clipboard_append(text)
        self.message(T.app.copied.format(text=text))

    # --- обработчики интерфейса ---

    def _on_startup(self) -> None:
        ok, msg = self.check_xray()
        if not ok:
            self.message(msg)
            self._tabs.select(self._settings)
        self.ctrl.sync()

    def _on_close(self) -> None:
        if self.tray and self.ctrl.store.settings.close_to_tray:
            self.withdraw()
        else:
            self._quit()

    def _quit(self) -> None:
        self.ctrl.shutdown()
        if self.tray:
            self.tray.stop()
        self.destroy()

    # --- события контроллера ---

    def _on_poll(self) -> None:
        try:
            for _ in range(500):
                kind, *args = self.ctrl.events.get_nowait()
                try:
                    self._events[kind](*args)
                except Exception:  # noqa: BLE001 — опрос не должен останавливаться
                    self.report_callback_exception(*sys.exc_info())
        except queue.Empty:
            pass
        self.after(100, self._on_poll)

    def _on_groups(self) -> None:
        self._subs.rebuild()

    def _on_group(self, sub_id: str) -> None:
        self._subs.rebuild_group(sub_id)

    def _on_bindings(self) -> None:
        self._subs.refresh_ports()
        self.ports.rebuild()

    def _on_ping(self, server_id: str) -> None:
        self._subs.update_ping(server_id)
        self.ports.refresh()

    def _on_stats(self, sys_stats: dict) -> None:
        self._sys_stats = sys_stats
        self.ports.refresh()
        self._update_core()

    def _on_core(self) -> None:
        self._update_core()
        self.ports.refresh()

    def _on_log(self, line: str) -> None:
        self._log.append(line)

    def _on_error(self, text: str) -> None:
        self.message(plain(text))
        self._log.append(T.app.log_error + plain(text))

    def _on_info(self, text: str) -> None:
        self.message(plain(text))
        self._log.append(plain(text))

    def _on_busy(self, sub_id: str, busy: bool) -> None:
        self._subs.set_busy(sub_id, busy)

    def _on_tray(self, action: str) -> None:
        if action == "show":
            self.deiconify()
            self.lift()
            self.focus_force()
        elif action == "start_all":
            self.ctrl.set_all(True)
        elif action == "stop_all":
            self.ctrl.set_all(False)
        elif action == "exit":
            self._quit()
