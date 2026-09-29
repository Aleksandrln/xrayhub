"""Главное окно."""
from __future__ import annotations

import queue
import sys
import tkinter as tk
import traceback
from tkinter import filedialog, messagebox, ttk

from app import Controller
from common import winapi
from engine.core import State
from servers.subscription import Subscription
from store import MANUAL, Binding
from .dialogs import LinksDialog, PortDialog, SubscriptionDialog
from .subscriptions import GroupSection, bind_tree
from .theme import (ACCENT, BADGE, BG, CARD, GREEN, GREY, MUTED, PANEL, RED, TEXT, YELLOW, fmt_bytes, fmt_speed,
                    fmt_uptime, font, ping_text, plain, px, setup, split_flag, ttk_style)
from .widgets import ScrollFrame

_LOG_LIMIT = 3000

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
        e.widget.focus_set()
        m = tk.Menu(e.widget, tearoff=False)
        for label, ev in (("Вырезать", "<<Cut>>"), ("Копировать", "<<Copy>>"), ("Вставить", "<<Paste>>"),
                          ("Выделить всё", "<<SelectAll>>")):
            m.add_command(label=label, command=lambda ev=ev: e.widget.event_generate(ev))
        m.tk_popup(e.x_root, e.y_root)

    for cls in ("TEntry", "Text"):
        root.bind_class(cls, "<Control-KeyPress>", on_key, add="+")
        root.bind_class(cls, "<Button-3>", on_menu, add="+")


class _PortCard(tk.Frame):
    def __init__(self, master, win: "MainWindow", b: Binding) -> None:
        super().__init__(master, bg=CARD)
        self.win, self.binding = win, b
        ctrl = win.ctrl
        srv = ctrl.store.resolve(b)
        sub = ctrl.store.subscription(b.sub_id)
        host = "0.0.0.0" if ctrl.store.settings.listen_lan else "127.0.0.1"

        top = tk.Frame(self, bg=CARD)
        top.pack(fill="x", padx=px(12), pady=px(10, 0))
        self.dot = tk.Label(top, text="●", bg=CARD, fg=win.binding_color(b), font=font(10))
        self.dot.pack(side="left")
        tk.Label(top, text=f"{host}:{b.port}", bg=CARD, fg=TEXT, font=font(11, "bold")).pack(side="left", padx=px(6))
        self.on = tk.BooleanVar(value=b.enabled)
        switch = ttk.Checkbutton(top, style=ttk_style(CARD, "Switch.TCheckbutton"), variable=self.on,
                                 command=lambda: ctrl.set_enabled(b.id, self.on.get()))
        if not b.server_id:
            switch.state(["disabled"])
        switch.pack(side="right")

        cc, name = split_flag(srv.name) if srv else ("", b.server_name or "сервер не выбран")
        line = tk.Frame(self, bg=CARD)
        line.pack(fill="x", padx=px(12), pady=px(4, 0))
        if cc:
            tk.Label(line, text=cc, bg=BADGE, fg=TEXT, font=font(7, "bold"), padx=px(3)).pack(side="left",
                                                                                            padx=px(0, 6))
        tk.Label(line, text=name + ("" if srv or not b.server_name else "  (нет в подписке)"), bg=CARD,
                 fg=TEXT if srv else RED, font=font(9), anchor="w").pack(side="left", fill="x")
        tk.Label(self, text=sub.name if sub else "Добавленные вручную" if b.sub_id == MANUAL else "",
                 bg=CARD, fg=MUTED, font=font(8), anchor="w").pack(fill="x", padx=px(12))

        self.status = tk.Label(self, text="", bg=CARD, fg=MUTED, font=font(8), anchor="w", justify="left",
                               wraplength=px(280))
        self.status.pack(fill="x", padx=px(12), pady=px(4, 0))

        bar = tk.Frame(self, bg=CARD)
        bar.pack(fill="x", padx=px(8), pady=px(4, 8))
        tool = ttk_style(CARD, "Toolbutton")
        ttk.Button(bar, text="Копировать", style=tool,
                   command=lambda: win.copy(f"socks5://127.0.0.1:{b.port}")).pack(side="left")
        ttk.Button(bar, text="Пинг", style=tool, command=lambda: ctrl.ping_binding(b.id)).pack(side="left")
        self.ping = tk.Label(bar, text="", bg=CARD, fg=MUTED, font=font(9))
        self.ping.pack(side="left", padx=px(2))
        ttk.Button(bar, text="✕", style=tool, command=lambda: ctrl.remove_binding(b.id)).pack(side="right")
        ttk.Button(bar, text="Порт…", style=tool, command=lambda: win._change_port(b)).pack(side="right")
        self._server_id = srv.id if srv else ""
        bind_tree(self, "<Button-3>", lambda e: win.binding_menu(b, e))
        self.refresh()

    def refresh(self) -> None:
        ctrl, b = self.win.ctrl, self.binding
        self.dot.configure(fg=self.win.binding_color(b))
        text, color = self.win._binding_status(b)
        st = ctrl.stats.get(b.port)
        if st and color == GREEN:
            text += f"   ↑ {fmt_speed(st['up'])}   ↓ {fmt_speed(st['down'])}"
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

        self.title("XrayHub")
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
        nav = tk.Frame(self, bg=PANEL, width=px(64))
        nav.pack(side="left", fill="y")
        nav.pack_propagate(False)
        tk.Label(nav, text="XH", bg=PANEL, fg=ACCENT, font=font(13, "bold")).pack(pady=px(14, 18))
        self._nav_items = {}
        for key, glyph, tip in (("subs", "☰", "Подписки"), ("log", "≣", "Лог"), ("settings", "⚙", "Настройки")):
            item = tk.Frame(nav, bg=PANEL, cursor="hand2")
            item.pack(fill="x", padx=px(4), pady=px(3))
            tk.Label(item, text=glyph, bg=PANEL, fg=TEXT, font=font(16)).pack(pady=px(4, 0))
            tk.Label(item, text=tip, bg=PANEL, fg=MUTED, font=font(7)).pack(pady=px(0, 4))
            bind_tree(item, "<Button-1>", lambda _e, k=key: self._show(k))
            self._nav_items[key] = item
        self._content = tk.Frame(self, bg=BG)
        self._content.pack(side="left", fill="both", expand=True)
        self._toast = tk.Label(self, text="", bg=RED, fg="white", font=font(9), padx=px(12), pady=px(6),
                               wraplength=px(700), justify="left")

    def _show(self, key: str) -> None:
        for k, page in self._pages.items():
            page.pack_forget()
            item = self._nav_items[k]
            for w in (item, *item.winfo_children()):
                w.configure(bg=BADGE if k == key else PANEL)
        self._pages[key].pack(fill="both", expand=True)

    def _build_subs_page(self) -> tk.Frame:
        page = tk.Frame(self._content, bg=BG)

        right = tk.Frame(page, bg=PANEL, width=px(340))
        right.pack(side="right", fill="y")
        right.pack_propagate(False)
        head = tk.Frame(right, bg=PANEL)
        head.pack(fill="x", padx=px(14), pady=px(16, 8))
        tk.Label(head, text="Порты", bg=PANEL, fg=TEXT, font=font(16, "bold")).pack(side="left")
        ttk.Button(head, text="Стоп все", style=ttk_style(PANEL),
                   command=lambda: self.ctrl.set_all(False)).pack(side="right")
        ttk.Button(head, text="Старт все", style=ttk_style(PANEL),
                   command=lambda: self.ctrl.set_all(True)).pack(side="right", padx=px(6))
        self._cards_box = ScrollFrame(right, PANEL)
        self._cards_box.pack(fill="both", expand=True, padx=px(8, 0))
        self._cards_empty = tk.Label(self._cards_box.body, bg=PANEL, fg=MUTED, font=font(9), justify="left",
                                     wraplength=px(280), text="Нет портов.\n\nКлик по серверу в подписке — поднять "
                                     "порт с этим сервером. «+ порт» в заголовке подписки — ещё один порт на ту же "
                                     "подписку.")
        core_bar = tk.Frame(right, bg=CARD)
        core_bar.pack(fill="x", side="bottom")
        self._core_dot = tk.Label(core_bar, text="●", bg=CARD, fg=GREY, font=font(10))
        self._core_dot.pack(side="left", padx=px(12, 4), pady=px(10))
        self._core_lbl = tk.Label(core_bar, text="Ядро остановлено", bg=CARD, fg=MUTED, font=font(9),
                                  anchor="w", justify="left", wraplength=px(250))
        self._core_lbl.pack(side="left", fill="x", expand=True)
        ttk.Button(core_bar, text="⟳", style=ttk_style(CARD, "Toolbutton"),
                   command=self.ctrl.restart_core).pack(side="right", padx=px(8))

        left = tk.Frame(page, bg=BG)
        left.pack(side="left", fill="both", expand=True)
        top = tk.Frame(left, bg=BG)
        top.pack(fill="x", padx=px(18), pady=px(16, 10))
        tk.Label(top, text="Подписки", bg=BG, fg=TEXT, font=font(16, "bold")).pack(side="left")
        ttk.Button(top, text="⚡ Пинг", command=self._ping_all).pack(side="right")
        ttk.Button(top, text="↻ Обновить", command=self.ctrl.refresh_all).pack(side="right", padx=px(6))
        ttk.Button(top, text="+ Ссылки", command=self.add_links).pack(side="right")
        ttk.Button(top, text="+ Подписка", style="Accent.TButton",
                   command=self._add_subscription).pack(side="right", padx=px(6))
        self._search = ttk.Entry(left, placeholder="Поиск по серверам", font=font(10))
        self._search.pack(fill="x", padx=px(18), pady=px(0, 10))
        self._search.bind("<KeyRelease>", self._on_search)
        self._groups_box = ScrollFrame(left, BG)
        self._groups_box.pack(fill="both", expand=True, padx=px(12, 0), pady=px(0, 8))
        self._groups_empty = tk.Label(self._groups_box.body, bg=BG, fg=MUTED, font=font(10), justify="left",
                                      text="Подписок нет. Нажмите «+ Подписка» или «+ Ссылки».")
        return page

    def _build_log_page(self) -> tk.Frame:
        page = tk.Frame(self._content, bg=BG)
        top = tk.Frame(page, bg=BG)
        top.pack(fill="x", padx=px(18), pady=px(16, 10))
        tk.Label(top, text="Лог", bg=BG, fg=TEXT, font=font(16, "bold")).pack(side="left")
        ttk.Button(top, text="Очистить", command=lambda: self._log_clear()).pack(side="right")
        box = tk.Frame(page, bg=CARD)
        box.pack(fill="both", expand=True, padx=px(18), pady=px(0, 18))
        self._log = tk.Text(box, font=("Consolas", 10), bg=CARD, fg=TEXT, insertbackground=TEXT, wrap="none",
                            borderwidth=0, highlightthickness=0, padx=px(8), pady=px(6), state="disabled")
        ys = ttk.Scrollbar(box, command=self._log.yview, style=ttk_style(CARD, "Vertical.TScrollbar"))
        xs = ttk.Scrollbar(box, orient="horizontal", command=self._log.xview,
                           style=ttk_style(CARD, "Horizontal.TScrollbar"))
        self._log.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        ys.pack(side="right", fill="y")
        xs.pack(side="bottom", fill="x")
        self._log.pack(side="left", fill="both", expand=True)
        return page

    def _build_settings_page(self) -> tk.Frame:
        s = self.ctrl.store.settings
        page = tk.Frame(self._content, bg=BG)
        tk.Label(page, text="Настройки", bg=BG, fg=TEXT, font=font(16, "bold")).pack(anchor="w", padx=px(18),
                                                                                    pady=px(16, 10))
        box = tk.Frame(page, bg=CARD)
        box.pack(fill="x", padx=px(18))
        box.grid_columnconfigure(1, weight=1)

        def row(r, label, widget_fn, hint="", stretch=True):
            tk.Label(box, text=label, bg=CARD, fg=TEXT, font=font(10), anchor="w").grid(
                row=r * 2, column=0, sticky="w", padx=px(14), pady=px(12, 0))
            w = widget_fn(box)
            w.grid(row=r * 2, column=1, sticky="ew" if stretch else "w", padx=px(14), pady=px(12, 0))
            tk.Label(box, text=hint, bg=CARD, fg=MUTED, font=font(8), anchor="w").grid(
                row=r * 2 + 1, column=1, sticky="w", padx=px(14))
            return w

        def path_widget(parent):
            f = tk.Frame(parent, bg=CARD)
            self._xray_entry = ttk.Entry(f, style=ttk_style(CARD, "TEntry"), font=font(9))
            self._xray_entry.insert(0, s.xray_path)
            self._xray_entry.pack(side="left", fill="x", expand=True)
            ttk.Button(f, text="Обзор…", style=ttk_style(CARD),
                       command=self._browse_xray).pack(side="left", padx=px(6, 0))
            return f
        row(0, "Путь к xray.exe", path_widget, "Рядом должны лежать geoip.dat и geosite.dat (есть в архиве Xray-core)")

        switch = ttk_style(CARD, "Switch.TCheckbutton")
        self._lan_var = tk.BooleanVar(value=s.listen_lan)
        row(1, "Доступ из локальной сети", lambda p: ttk.Checkbutton(p, style=switch, variable=self._lan_var),
            "Порты слушают 0.0.0.0 — к ним смогут подключаться другие устройства в сети", stretch=False)
        self._port_entry = row(2, "Первый порт", lambda p: ttk.Entry(p, width=8, style=ttk_style(CARD, "TEntry")),
                               "С него начинается нумерация новых портов", stretch=False)
        self._port_entry.insert(0, str(s.first_port))
        self._url_entry = row(3, "URL проверки задержки",
                              lambda p: ttk.Entry(p, style=ttk_style(CARD, "TEntry"), font=font(9)),
                              "Используется для пинга и для Auto-балансировщиков (leastPing)")
        self._url_entry.insert(0, s.probe_url)
        self._level_var = tk.StringVar(value=s.loglevel)
        row(4, "Уровень лога ядра", lambda p: ttk.Combobox(
            p, values=["debug", "info", "warning", "error", "none"], textvariable=self._level_var, width=9,
            state="readonly", style=ttk_style(CARD, "TCombobox")), "", stretch=False)
        self._tray_var = tk.BooleanVar(value=s.close_to_tray)
        row(5, "Закрывать в трей", lambda p: ttk.Checkbutton(p, style=switch, variable=self._tray_var),
            "Крестик прячет окно, порты продолжают работать. Выход — из меню значка в трее", stretch=False)
        tk.Frame(box, bg=CARD, height=px(12)).grid(row=20, column=0)
        ttk.Button(page, text="Сохранить", style="Accent.TButton",
                   command=self._save_settings).pack(anchor="e", padx=px(18), pady=px(12))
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
            self._log_append("[сбой] " + text.rstrip())
            self._show_toast(f"Внутренняя ошибка: {exc.__name__}: {val} — подробности в логе")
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
            self._log_append("[ошибка] " + plain(args[0]))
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
        for sid, title in groups:
            sec = GroupSection(self._groups_box.body, self, sid, title)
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
            return "выключен", GREY
        if b.port in ctrl.port_errors:
            return ctrl.port_errors[b.port], RED
        if not ctrl.store.resolve(b):
            return "сервер не найден в подписке", RED
        st = ctrl.core_state
        if st == State.RUNNING:
            return ("работает", GREEN) if b.port in ctrl.core.active else ("применяется…", YELLOW)
        if st in (State.STARTING, State.RESTARTING):
            return "запуск ядра…", YELLOW
        if st == State.FAILED:
            return "ошибка ядра — см. лог", RED
        return "ожидание", YELLOW

    def binding_color(self, b: Binding) -> str:
        return self._binding_status(b)[1]

    def _update_core(self) -> None:
        st, ctrl = self.ctrl.core_state, self.ctrl
        color = {State.RUNNING: GREEN, State.STARTING: YELLOW, State.RESTARTING: YELLOW,
                 State.FAILED: RED}.get(st, GREY)
        text = {State.RUNNING: "Ядро работает", State.STARTING: "Запуск ядра…", State.RESTARTING: "Перезапуск…",
                State.FAILED: "Ядро: ошибка", State.STOPPED: "Ядро остановлено"}[st]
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
            self.tray.set_tooltip(f"XrayHub — {text.splitlines()[0]}")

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
        self._show_toast("Скопировано", color=GREEN)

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
        if messagebox.askyesno("Удалить подписку", f"Удалить «{sub.name}» и её порты?", parent=self):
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

    def binding_menu(self, b: Binding, event) -> None:
        m = tk.Menu(self, tearoff=False)
        m.add_command(label="Выключить" if b.enabled else "Включить",
                      command=lambda: self.ctrl.set_enabled(b.id, not b.enabled))
        m.add_command(label="Изменить порт…", command=lambda: self._change_port(b))
        m.add_command(label="Копировать socks5://127.0.0.1:%d" % b.port,
                      command=lambda: self.copy(f"socks5://127.0.0.1:{b.port}"))
        m.add_command(label="Копировать http://127.0.0.1:%d" % b.port,
                      command=lambda: self.copy(f"http://127.0.0.1:{b.port}"))
        m.add_separator()
        m.add_command(label="Удалить порт", command=lambda: self.ctrl.remove_binding(b.id))
        m.tk_popup(event.x_root, event.y_root)

    def _browse_xray(self) -> None:
        path = filedialog.askopenfilename(parent=self, title="xray.exe",
                                          filetypes=[("xray", "xray.exe xray"), ("Все файлы", "*")])
        if path:
            self._xray_entry.delete(0, "end")
            self._xray_entry.insert(0, path)

    def _save_settings(self) -> None:
        s = self.ctrl.store.settings
        try:
            first_port = int(self._port_entry.get())
        except ValueError:
            self._show_toast("Первый порт — число")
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
        self._show_toast(msg if not ok else f"Сохранено · {msg}", color=GREEN if ok else RED)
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
