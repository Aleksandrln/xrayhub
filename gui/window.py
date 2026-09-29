"""Главное окно."""
from __future__ import annotations

import queue
import sys
import tkinter as tk
import traceback
from tkinter import filedialog, messagebox

from app import Controller
from common import winapi
from engine.core import State
from servers.subscription import Subscription
from store import MANUAL, Binding
from .dialogs import LinksDialog, PortDialog, SubscriptionDialog
from .subscriptions import GroupSection
from .texts import T
from .theme import (ACCENT, BADGE, BG, CARD, GREEN, GREY, MUTED, PANEL, RED, TEXT, YELLOW, fmt_bytes, fmt_speed,
                    fmt_uptime, ping_text, plain, px, setup, split_flag)
from .widgets import (Form, ScrollFrame, TextBox, bind_tree, button, combo, entry, frame, header, label, popup,
                      switch)

_LOG_LIMIT = 3000
_LOGLEVELS = ["debug", "info", "warning", "error", "none"]

# Физические коды V/C/X/A (Windows VK / X11). Tk связывает <<Paste>> и др. с keysym латиницы,
# поэтому при русской раскладке Ctrl+V приходит как Ctrl+«м» и ничего не делает.
_EDIT_KEYS = ({86: "<<Paste>>", 67: "<<Copy>>", 88: "<<Cut>>", 65: "<<SelectAll>>"} if sys.platform == "win32"
              else {55: "<<Paste>>", 54: "<<Copy>>", 53: "<<Cut>>", 38: "<<SelectAll>>"})


def _edit_bindings(root: tk.Misc) -> None:
    """Ctrl+V/C/X/A при любой раскладке и меню правой кнопки во всех полях ввода приложения."""
    def on_key(e):
        ev = _EDIT_KEYS.get(e.keycode)
        if ev and e.keysym.lower() not in ("v", "c", "x", "a"):
            e.widget.event_generate(ev)
            return "break"

    def on_menu(e):
        w = e.widget
        w.focus_set()
        popup(w, [(text, lambda ev=ev: w.event_generate(ev)) for text, ev in (
            (T.edit.cut, "<<Cut>>"), (T.edit.copy, "<<Copy>>"), (T.edit.paste, "<<Paste>>"),
            (T.edit.select_all, "<<SelectAll>>"))])

    for cls in ("TEntry", "Text"):
        root.bind_class(cls, "<Control-KeyPress>", on_key, add="+")
        root.bind_class(cls, "<Button-3>", on_menu, add="+")


class _PortCard(tk.Frame):
    def __init__(self, master, win: "MainWindow", b: Binding) -> None:
        super().__init__(master, bg=CARD)
        self.win, self.binding = win, b
        ctrl = win.ctrl
        srv = ctrl.store.resolve(b)
        host = "0.0.0.0" if ctrl.store.settings.listen_lan else "127.0.0.1"

        top = frame(self)
        top.pack(fill="x", padx=px(12), pady=px(10, 0))
        self.dot = label(top, "●", color=win.binding_color(b))
        self.dot.pack(side="left")
        label(top, f"{host}:{b.port}", 11, bold=True).pack(side="left", padx=px(6))
        self.on = tk.BooleanVar(value=b.enabled)
        sw = switch(top, self.on, lambda: ctrl.set_enabled(b.id, self.on.get()))
        if not b.server_id:
            sw.state(["disabled"])
        sw.pack(side="right")

        cc, name = split_flag(srv.name) if srv else ("", b.server_name or T.ports.no_server)
        line = frame(self)
        line.pack(fill="x", padx=px(12), pady=px(4, 0))
        if cc:
            label(line, cc, 7, bold=True, bg=BADGE, padx=px(3)).pack(side="left", padx=px(0, 6))
        label(line, name + ("" if srv or not b.server_name else T.ports.missing), 9, TEXT if srv else RED,
              anchor="w").pack(side="left", fill="x")
        label(self, win.group_title(b.sub_id), 8, MUTED, anchor="w").pack(fill="x", padx=px(12))

        self.status = label(self, "", 8, MUTED, anchor="w", justify="left", wraplength=px(280))
        self.status.pack(fill="x", padx=px(12), pady=px(4, 0))

        bar = frame(self)
        bar.pack(fill="x", padx=px(8), pady=px(4, 8))
        button(bar, T.ports.copy, lambda: win.copy(f"socks5://127.0.0.1:{b.port}"), "tool").pack(side="left")
        button(bar, T.ports.ping, lambda: ctrl.ping_binding(b.id), "tool").pack(side="left")
        self.ping = label(bar, "", 9, MUTED)
        self.ping.pack(side="left", padx=px(2))
        button(bar, T.ports.remove, lambda: ctrl.remove_binding(b.id), "tool").pack(side="right")
        button(bar, T.ports.change, lambda: win._change_port(b), "tool").pack(side="right")
        self._server_id = srv.id if srv else ""
        bind_tree(self, "<Button-3>", lambda _e: win.binding_menu(b))
        self.refresh()

    def refresh(self) -> None:
        ctrl, b = self.win.ctrl, self.binding
        self.dot.configure(fg=self.win.binding_color(b))
        text, color = self.win._binding_status(b)
        st = ctrl.stats.get(b.port)
        if st and color == GREEN:
            text += T.ports.traffic.format(up=fmt_speed(st["up"]), down=fmt_speed(st["down"]))
        self.status.configure(text=text, fg=color if color in (RED, YELLOW) else MUTED)
        ptxt, pcolor = ping_text(ctrl.pings.get(self._server_id, False))
        self.ping.configure(text=ptxt, fg=pcolor)


class MainWindow(tk.Tk):
    def __init__(self, ctrl: Controller) -> None:
        super().__init__()
        setup(self)
        self.configure(bg=BG)
        self.ctrl = ctrl
        self.query = ""
        self._sections: dict[str, GroupSection] = {}
        self._cards: dict[str, _PortCard] = {}
        self._sys_stats: dict = {}
        self.tray = None
        self._search_job = None
        self._toast_job = None
        self._version = ""

        self.title(T.app.name)
        self.geometry("%dx%d" % px(1180, 720))
        self.minsize(*px(900, 520))
        winapi.dark_title_bar(self)
        _edit_bindings(self)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self._build_nav()
        self._pages = {"subs": self._build_subs_page(), "log": self._build_log_page(),
                       "settings": self._build_settings_page()}
        self._show("subs")
        self._rebuild_groups()
        self._rebuild_cards()
        self.after(100, self._poll)
        self.after(300, self._startup_check)

    # --- каркас ---

    def _build_nav(self) -> None:
        nav = frame(self, PANEL, width=px(64))
        nav.pack(side="left", fill="y")
        nav.pack_propagate(False)
        label(nav, T.nav.logo, 13, ACCENT, bold=True).pack(pady=px(14, 18))
        self._nav_items = {}
        for key, glyph, caption in (("subs", "☰", T.nav.subs), ("log", "≣", T.nav.log),
                                    ("settings", "⚙", T.nav.settings)):
            item = frame(nav, cursor="hand2")
            item.pack(fill="x", padx=px(4), pady=px(3))
            label(item, glyph, 16).pack(pady=px(4, 0))
            label(item, caption, 7, MUTED).pack(pady=px(0, 4))
            bind_tree(item, "<Button-1>", lambda _e, k=key: self._show(k))
            self._nav_items[key] = item
        self._content = frame(self)
        self._content.pack(side="left", fill="both", expand=True)
        self._toast = label(self, "", 9, "white", bg=RED, padx=px(12), pady=px(6), wraplength=px(700),
                            justify="left")

    def _show(self, key: str) -> None:
        for k, page in self._pages.items():
            page.pack_forget()
            item = self._nav_items[k]
            for w in (item, *item.winfo_children()):
                w.configure(bg=BADGE if k == key else PANEL)
        self._pages[key].pack(fill="both", expand=True)

    def _build_subs_page(self) -> tk.Frame:
        page = frame(self._content)

        right = frame(page, PANEL, width=px(340))
        right.pack(side="right", fill="y")
        right.pack_propagate(False)
        header(right, T.ports.title, (T.ports.start_all, lambda: self.ctrl.set_all(True)),
               (T.ports.stop_all, lambda: self.ctrl.set_all(False))).pack(fill="x", padx=px(14), pady=px(16, 8))
        self._cards_box = ScrollFrame(right)
        self._cards_box.pack(fill="both", expand=True, padx=px(8, 0))
        self._cards_empty = label(self._cards_box.body, T.ports.empty, 9, MUTED, justify="left",
                                  wraplength=px(280))
        core_bar = frame(right, CARD)
        core_bar.pack(fill="x", side="bottom")
        self._core_dot = label(core_bar, "●", color=GREY)
        self._core_dot.pack(side="left", padx=px(12, 4), pady=px(10))
        self._core_lbl = label(core_bar, T.core.stopped, 9, MUTED, anchor="w", justify="left", wraplength=px(250))
        self._core_lbl.pack(side="left", fill="x", expand=True)
        button(core_bar, T.ports.restart_core, self.ctrl.restart_core, "tool").pack(side="right", padx=px(8))

        left = frame(page)
        left.pack(side="left", fill="both", expand=True)
        header(left, T.subs.title, (T.subs.add_sub, self._add_subscription, "accent"),
               (T.subs.add_links, self.add_links), (T.subs.refresh, self.ctrl.refresh_all),
               (T.subs.ping, self._ping_all)).pack(fill="x", padx=px(18), pady=px(16, 10))
        self._search = entry(left, placeholder=T.subs.search)
        self._search.pack(fill="x", padx=px(18), pady=px(0, 10))
        self._search.bind("<KeyRelease>", self._on_search)
        self._groups_box = ScrollFrame(left)
        self._groups_box.pack(fill="both", expand=True, padx=px(12, 0), pady=px(0, 8))
        self._groups_empty = label(self._groups_box.body, T.subs.empty, color=MUTED, justify="left")
        return page

    def _build_log_page(self) -> tk.Frame:
        page = frame(self._content)
        header(page, T.log.title, (T.log.clear, self._log_clear)).pack(fill="x", padx=px(18), pady=px(16, 10))
        box = TextBox(page, wrap="none", state="disabled")
        box.pack(fill="both", expand=True, padx=px(18), pady=px(0, 18))
        self._log = box.text
        return page

    def _build_settings_page(self) -> tk.Frame:
        s = self.ctrl.store.settings
        page = frame(self._content)
        header(page, T.settings.title).pack(fill="x", padx=px(18), pady=px(16, 10))
        form = Form(page, inline=True, bg=CARD)
        form.pack(fill="x", padx=px(18))

        path = frame(form)
        self._xray_entry = entry(path, s.xray_path, 9)
        self._xray_entry.pack(side="left", fill="x", expand=True)
        button(path, T.settings.browse, self._browse_xray).pack(side="left", padx=px(6, 0))
        form.field(T.settings.xray, path, T.settings.xray_hint)

        self._lan_var = tk.BooleanVar(value=s.listen_lan)
        form.field(T.settings.lan, switch(form, self._lan_var), T.settings.lan_hint, stretch=False)
        self._port_entry = form.field(T.settings.first_port, entry(form, str(s.first_port), width=8),
                                      T.settings.first_port_hint, stretch=False)
        self._url_entry = form.field(T.settings.probe_url, entry(form, s.probe_url, 9), T.settings.probe_url_hint)
        self._level_var = tk.StringVar(value=s.loglevel)
        form.field(T.settings.loglevel, combo(form, _LOGLEVELS, self._level_var, width=9), stretch=False)
        self._tray_var = tk.BooleanVar(value=s.close_to_tray)
        form.field(T.settings.tray, switch(form, self._tray_var), T.settings.tray_hint, stretch=False)

        button(page, T.settings.save, self._save_settings, "accent").pack(anchor="e", padx=px(18), pady=px(12))
        return page

    # --- события контроллера ---

    def _poll(self) -> None:
        try:
            for _ in range(500):
                event = self.ctrl.events.get_nowait()
                try:
                    self._handle(*event)
                except Exception:  # noqa: BLE001 — опрос не должен останавливаться
                    self.report_callback_exception(*sys.exc_info())
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def report_callback_exception(self, exc, val, tb) -> None:
        """Исключения в обработчиках Tk → лог и тост (под pythonw stderr нет)."""
        text = "".join(traceback.format_exception(exc, val, tb))
        if sys.stderr:
            sys.stderr.write(text)
        try:
            self._log_append(T.app.log_crash + text.rstrip())
            self._show_toast(T.app.crash.format(error=f"{exc.__name__}: {val}"))
        except Exception:  # noqa: BLE001 — окно уже разрушено
            pass

    def _handle(self, kind: str, *args) -> None:
        if kind == "groups":
            self._rebuild_groups()
        elif kind == "group":
            if sec := self._sections.get(args[0]):
                sec.rebuild(self.query)
            else:
                self._rebuild_groups()
        elif kind == "bindings":
            for sec in self._sections.values():
                sec.refresh_bindings()
            self._rebuild_cards()
        elif kind == "ping":
            for sec in self._sections.values():
                sec.update_ping(args[0])
            for c in self._cards.values():
                c.refresh()
        elif kind == "stats":
            self._sys_stats = args[0]
            for c in self._cards.values():
                c.refresh()
            self._update_core()
        elif kind == "core":
            self._update_core()
            for sec in self._sections.values():
                sec.refresh_bindings()
            for c in self._cards.values():
                c.refresh()
        elif kind == "log":
            self._log_append(args[0])
        elif kind == "error":
            self._show_toast(plain(args[0]))
            self._log_append(T.app.log_error + plain(args[0]))
        elif kind == "info":
            self._show_toast(plain(args[0]), color=GREEN)
            self._log_append(plain(args[0]))
        elif kind == "busy":
            if sec := self._sections.get(args[0]):
                sec.set_busy(args[1])
        elif kind == "tray":
            self._tray_action(args[0])

    # --- отрисовка ---

    def _rebuild_groups(self) -> None:
        groups = self.ctrl.store.groups()
        for sid in list(self._sections):
            self._sections.pop(sid).destroy()
        self._groups_empty.pack_forget()
        for sid in groups:
            sec = GroupSection(self._groups_box.body, self, sid)
            sec.pack(fill="x", pady=px(0, 12), padx=px(0, 10))
            self._sections[sid] = sec
            try:
                sec.rebuild(self.query)
            except Exception:  # noqa: BLE001 — сбой одной группы не скрывает остальные
                self.report_callback_exception(*sys.exc_info())
        if not groups:
            self._groups_empty.pack(anchor="w", pady=px(20), padx=px(6))

    def _rebuild_cards(self) -> None:
        for c in self._cards.values():
            c.destroy()
        self._cards.clear()
        self._cards_empty.pack_forget()
        for b in sorted(self.ctrl.store.bindings, key=lambda x: x.port):
            card = _PortCard(self._cards_box.body, self, b)
            card.pack(fill="x", pady=px(0, 8), padx=px(0, 8))
            self._cards[b.id] = card
        if not self._cards:
            self._cards_empty.pack(anchor="w", pady=px(10), padx=px(6))

    def _binding_status(self, b: Binding) -> tuple[str, str]:
        ctrl = self.ctrl
        if not b.enabled:
            return T.status.off, GREY
        if b.port in ctrl.port_errors:
            return ctrl.port_errors[b.port], RED
        if not ctrl.store.resolve(b):
            return T.status.server_missing, RED
        st = ctrl.core_state
        if st == State.RUNNING:
            return (T.status.running, GREEN) if b.port in ctrl.core.active else (T.status.applying, YELLOW)
        if st in (State.STARTING, State.RESTARTING):
            return T.status.starting, YELLOW
        if st == State.FAILED:
            return T.status.failed, RED
        return T.status.waiting, YELLOW

    def binding_color(self, b: Binding) -> str:
        return self._binding_status(b)[1]

    def group_title(self, sub_id: str) -> str:
        if sub_id == MANUAL:
            return T.subs.manual
        sub = self.ctrl.store.subscription(sub_id)
        return sub.name if sub else ""

    def _update_core(self) -> None:
        st, ctrl = self.ctrl.core_state, self.ctrl
        color = {State.RUNNING: GREEN, State.STARTING: YELLOW, State.RESTARTING: YELLOW,
                 State.FAILED: RED}.get(st, GREY)
        text = {State.RUNNING: T.core.running, State.STARTING: T.core.starting, State.RESTARTING: T.core.restarting,
                State.FAILED: T.core.failed, State.STOPPED: T.core.stopped}[st]
        if st == State.RUNNING and self._sys_stats:
            mem = self._sys_stats.get("Sys") or self._sys_stats.get("Alloc") or 0
            text += f" · {fmt_bytes(mem)} · {fmt_uptime(int(self._sys_stats.get('Uptime', 0)))}"
        if self._version and st == State.RUNNING:
            text += "\n" + " ".join(self._version.split()[:2])  # «Xray 26.3.27»
        if st == State.FAILED and ctrl.core_detail:
            text += "\n" + ctrl.core_detail.splitlines()[0][:120]
        self._core_dot.configure(fg=color)
        self._core_lbl.configure(text=text)
        if self.tray:
            self.tray.set_tooltip(T.app.tooltip.format(status=text.splitlines()[0]))

    def _log_append(self, line: str) -> None:
        self._log.configure(state="normal")
        self._log.insert("end", line + "\n")
        lines = int(self._log.index("end-1c").split(".")[0])
        if lines > _LOG_LIMIT:
            self._log.delete("1.0", f"{lines - _LOG_LIMIT}.0")
        self._log.see("end")
        self._log.configure(state="disabled")

    def _log_clear(self) -> None:
        self._log.configure(state="normal")
        self._log.delete("1.0", "end")
        self._log.configure(state="disabled")

    def _show_toast(self, text: str, color: str = RED) -> None:
        self._toast.configure(text=text, bg=color)
        self._toast.place(relx=0.5, rely=1.0, y=-px(16), anchor="s")
        self._toast.lift()
        if self._toast_job:
            self.after_cancel(self._toast_job)
        self._toast_job = self.after(6000, self._toast.place_forget)

    # --- действия ---

    def _startup_check(self) -> None:
        ok, msg = self.ctrl.xray_ok()
        if ok:
            self._version = msg
        else:
            self._show_toast(msg)
            self._show("settings")
        self._update_core()
        self.ctrl.sync()

    def _on_search(self, _e=None) -> None:
        if self._search_job:
            self.after_cancel(self._search_job)
        self._search_job = self.after(250, self._apply_search)

    def _apply_search(self) -> None:
        self.query = self._search.get().strip()
        for sec in self._sections.values():
            sec.rebuild(self.query)

    def copy(self, text: str) -> None:
        self.clipboard_clear()
        self.clipboard_append(text)
        self._show_toast(T.app.copied, color=GREEN)

    def _ping_all(self) -> None:
        servers = [s for lst in self.ctrl.store.servers.values() for s in lst
                   if not self.query or self.query.lower() in s.name.lower()]
        self.ctrl.ping(servers)

    def _add_subscription(self) -> None:
        SubscriptionDialog(self, self.ctrl.add_subscription)

    def edit_subscription(self, sub: Subscription) -> None:
        def save(name, url, ua, hwid):
            sub.name, sub.url, sub.user_agent, sub.hwid = name or sub.name, url, ua, hwid
            self.ctrl.update_subscription(sub)
        SubscriptionDialog(self, save, sub)

    def delete_subscription(self, sub: Subscription) -> None:
        if messagebox.askyesno(T.subs.delete_title, T.subs.delete_ask.format(name=sub.name), parent=self):
            self.ctrl.remove_subscription(sub.id)

    def add_links(self) -> None:
        try:
            clip = self.clipboard_get()
        except tk.TclError:
            clip = ""
        initial = clip if "://" in clip or clip.strip().startswith(("{", "[")) else ""
        LinksDialog(self, self.ctrl.add_manual, initial)

    def _change_port(self, b: Binding) -> None:
        PortDialog(self, b.port, lambda p: self.ctrl.set_port(b.id, p))

    def binding_menu(self, b: Binding) -> None:
        socks, http = f"socks5://127.0.0.1:{b.port}", f"http://127.0.0.1:{b.port}"
        popup(self, [
            (T.ports.menu_disable if b.enabled else T.ports.menu_enable,
             lambda: self.ctrl.set_enabled(b.id, not b.enabled)),
            (T.ports.menu_change, lambda: self._change_port(b)),
            (T.ports.menu_copy.format(url=socks), lambda: self.copy(socks)),
            (T.ports.menu_copy.format(url=http), lambda: self.copy(http)),
            "-",
            (T.ports.menu_remove, lambda: self.ctrl.remove_binding(b.id)),
        ])

    def _browse_xray(self) -> None:
        path = filedialog.askopenfilename(parent=self, title="xray.exe",
                                          filetypes=[("xray", "xray.exe xray"), (T.settings.all_files, "*")])
        if path:
            self._xray_entry.delete(0, "end")
            self._xray_entry.insert(0, path)

    def _save_settings(self) -> None:
        s = self.ctrl.store.settings
        try:
            first_port = int(self._port_entry.get())
        except ValueError:
            self._show_toast(T.settings.first_port_error)
            return
        restart = (s.xray_path, s.listen_lan, s.loglevel, s.probe_url) != (
            self._xray_entry.get().strip(), self._lan_var.get(), self._level_var.get(), self._url_entry.get().strip())
        s.xray_path = self._xray_entry.get().strip()
        s.listen_lan = self._lan_var.get()
        s.loglevel = self._level_var.get()
        s.probe_url = self._url_entry.get().strip() or s.probe_url
        s.first_port = first_port
        s.close_to_tray = self._tray_var.get()
        self.ctrl.store.save()
        ok, msg = self.ctrl.xray_ok()
        self._version = msg if ok else ""
        self._show_toast(T.settings.saved.format(version=msg) if ok else msg, color=GREEN if ok else RED)
        if restart:
            self.ctrl.restart_core()
            self._rebuild_cards()

    # --- трей и закрытие ---

    def attach_tray(self, tray) -> None:
        self.tray = tray

    def _tray_action(self, action: str) -> None:
        if action == "show":
            self.deiconify()
            self.lift()
            self.focus_force()
        elif action == "start_all":
            self.ctrl.set_all(True)
        elif action == "stop_all":
            self.ctrl.set_all(False)
        elif action == "exit":
            self._quit_app()

    def _on_close(self) -> None:
        if self.tray and self.ctrl.store.settings.close_to_tray:
            self.withdraw()
        else:
            self._quit_app()

    def _quit_app(self) -> None:
        self.ctrl.shutdown()
        if self.tray:
            self.tray.close()
        self.destroy()
