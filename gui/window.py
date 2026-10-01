"""Главное окно: навигация, страницы, события контроллера, тосты, трей."""
from __future__ import annotations

import queue
import sys
import tkinter as tk
import traceback

from app.controller import Controller
from common import winapi
from .kit.cache import Batch, Cache
from .kit.icons import icon
from .kit.texts import T
from .kit.theme import ACCENT, BADGE, BG, GREEN, MUTED, PANEL, RED, TEXT, plain, px, setup
from .kit.widgets import bind_tree, edit_bindings, frame, label
from .pages.connections import ConnectionsPage
from .pages.groups import GroupsPanel
from .pages.log import LogPage
from .pages.rules import RulesPage
from .pages.settings import SettingsPage
from .pages.subscriptions import SubscriptionsView
from .present import core_status, tun_status


class MainWindow(tk.Tk):
    def __init__(self, ctrl: Controller) -> None:
        super().__init__()
        setup(self)
        self.configure(bg=BG)
        self.ctrl = ctrl
        self.tray = None
        self._sys_stats: dict = {}
        self._version = ""
        self._toast_job = None
        self._tray_tip = ""
        self._props = Cache()
        # Обработчики событий только ставят обновления в очередь: сотня пингов за такт — одна перерисовка.
        self._redraw = Batch(self._on_redraw_error)
        self._events = {
            "subs": self._on_subs, "sub": self._on_sub, "bindings": self._on_bindings,
            "ping": self._on_ping, "stats": self._on_stats, "core": self._on_core, "log": self._on_log,
            "error": self._on_error, "info": self._on_info, "busy": self._on_busy, "tray": self._on_tray,
            "rules": self._on_rules, "tun": self._on_tun, "conns": self._on_conns,
        }
        self._build()
        self._on_nav("subs")
        self.subs.rebuild()
        self.groups.rebuild()
        self._rules.rebuild()
        self._show_tun()
        self._rules.refresh()
        self.after(100, self._on_poll)
        self.after(300, self._on_startup)

    # --- построение ---

    def _build(self) -> None:
        self.title(T.app.name)
        self.geometry("%dx%d" % px(1220, 740))
        self.minsize(*px(900, 520))
        winapi.dark_title_bar(self)
        edit_bindings(self)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self._build_nav()
        content = frame(self)
        content.pack(side="left", fill="both", expand=True)
        subs = frame(content)
        self.groups = GroupsPanel(subs, self)
        self.groups.pack(side="right", fill="y")
        self.subs = SubscriptionsView(subs, self)
        self.subs.pack(side="left", fill="both", expand=True)
        self._log = LogPage(content)
        self._rules = RulesPage(content, self)
        self._conns = ConnectionsPage(content, self)
        self._pages = {"subs": subs, "rules": self._rules, "conns": self._conns, "log": self._log,
                       "settings": SettingsPage(content, self)}
        self._toast = label(self, "", 10, BG, bold=True, bg=RED, padx=px(12), pady=px(6), wraplength=px(700),
                            justify="left")

    def _build_nav(self) -> None:
        nav = frame(self, PANEL, width=px(76))
        nav.pack(side="left", fill="y")
        nav.pack_propagate(False)
        label(nav, T.nav.logo, 16, ACCENT, bold=True).pack(pady=px(16, 18))
        self._nav_items = {}
        for key, caption in (("subs", T.nav.subs), ("rules", T.nav.rules), ("conns", T.nav.conns),
                             ("log", T.nav.log), ("settings", T.nav.settings)):
            item = frame(nav, cursor="hand2")
            item.pack(fill="x", padx=px(6), pady=px(3))
            label(item).pack(pady=px(8, 2))
            label(item, caption, 9).pack(pady=px(0, 8))
            bind_tree(item, "<Button-1>", lambda _e, k=key: self._on_nav(k))
            self._nav_items[key] = item

    # --- общее для страниц ---

    def toast(self, text: str, color: str = RED) -> None:
        self._toast.configure(text=text, bg=color)
        self._toast.place(relx=0.5, rely=1.0, y=-px(16), anchor="s")
        self._toast.lift()
        if self._toast_job:
            self.after_cancel(self._toast_job)
        self._toast_job = self.after(6000, self._on_toast_timeout)

    def _on_toast_timeout(self) -> None:
        self._toast.place_forget()

    def check_xray(self) -> tuple[bool, str]:
        """Проверка xray; версия идёт в строку состояния ядра."""
        ok, msg = self.ctrl.xray_ok()
        self._version = msg if ok else ""
        self._update_core()
        return ok, msg

    def _update_core(self) -> None:
        text, color = core_status(self.ctrl, self._sys_stats, self._version)
        self.groups.show_core(text, color)
        tip = T.app.tooltip.format(status=text.splitlines()[0])
        if self.tray and tip != self._tray_tip:
            self._tray_tip = tip
            self.tray.set_tooltip(tip)

    def attach_tray(self, tray) -> None:
        self.tray = tray

    def report_callback_exception(self, exc, val, tb) -> None:
        """Исключения в обработчиках Tk → лог и тост (под pythonw stderr нет)."""
        text = "".join(traceback.format_exception(exc, val, tb))
        if sys.stderr:
            sys.stderr.write(text)
        try:
            self._log.append(T.app.log_crash + text.rstrip())
            self.toast(T.app.crash.format(error=f"{exc.__name__}: {val}"))
        except Exception:  # noqa: BLE001 — окно уже разрушено
            pass

    # --- обработчики интерфейса ---

    def _on_nav(self, key: str) -> None:
        for k, page in self._pages.items():
            if k != key:
                page.pack_forget()
            item, on = self._nav_items[k], k == key
            glyph, caption = item.winfo_children()
            bg = BADGE if on else PANEL
            self._props.set(item, bg=bg)
            self._props.set(glyph, bg=bg, image=icon(k, 22, ACCENT if on else MUTED))
            self._props.set(caption, bg=bg, fg=TEXT if on else MUTED)
        self._pages[key].pack(fill="both", expand=True)

    def on_copy(self, text: str) -> None:
        self.clipboard_clear()
        self.clipboard_append(text)
        self.toast(T.app.copied, color=GREEN)

    def on_set_routing(self, on: bool) -> None:
        """Переключатель «Маршрутизация». Без прав администратора sing-box запросит их через UAC."""
        self.ctrl.set_routing(on)

    def _on_startup(self) -> None:
        ok, msg = self.check_xray()
        if not ok:
            self.toast(msg)
            self._on_nav("settings")
        self.ctrl.sync()

    def _on_close(self) -> None:
        if self.tray and self.ctrl.store.settings.close_to_tray:
            self.withdraw()
        else:
            self._quit()

    def _quit(self) -> None:
        self.ctrl.shutdown()
        if self.tray:
            self.tray.close()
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
        self._redraw.flush()
        self.after(100, self._on_poll)

    def _on_redraw_error(self) -> None:
        self.report_callback_exception(*sys.exc_info())

    def _on_subs(self) -> None:
        self._redraw.add(self.subs.rebuild)

    def _on_sub(self, sub_id: str) -> None:
        self._redraw.add(self.subs.rebuild_section, sub_id)

    def _on_bindings(self) -> None:
        self._redraw.add(self.subs.refresh_bindings)
        self._redraw.add(self.groups.rebuild)
        self._redraw.add(self._rules.refresh)

    def _on_rules(self) -> None:
        self._redraw.add(self._rules.rebuild)

    def _on_conns(self) -> None:
        self._redraw.add(self._conns.show)

    def _on_tun(self) -> None:
        self._redraw.add(self._show_tun)
        self._redraw.add(self._rules.refresh)

    def _show_tun(self) -> None:
        text, color = tun_status(self.ctrl)
        self.groups.show_tun(text.splitlines()[0], color)

    def _on_ping(self, server_id: str) -> None:
        self._redraw.add(self.subs.update_ping, server_id)
        self._redraw.add(self.groups.refresh)

    def _on_stats(self, sys_stats: dict) -> None:
        self._sys_stats = sys_stats
        self._redraw.add(self.groups.refresh)
        self._redraw.add(self._update_core)

    def _on_core(self) -> None:
        self._redraw.add(self._update_core)
        self._redraw.add(self.subs.refresh_bindings)
        self._redraw.add(self.groups.refresh)

    def _on_log(self, line: str) -> None:
        self._log.append(line)

    def _on_error(self, text: str) -> None:
        self.toast(plain(text))
        self._log.append(T.app.log_error + plain(text))

    def _on_info(self, text: str) -> None:
        self.toast(plain(text), color=GREEN)
        self._log.append(plain(text))

    def _on_busy(self, sub_id: str, busy: bool) -> None:
        self.subs.set_busy(sub_id, busy)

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
