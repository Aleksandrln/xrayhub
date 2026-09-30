"""Модальные диалоги."""
from __future__ import annotations

import tkinter as tk
import uuid
from dataclasses import replace
from tkinter import ttk
from typing import Callable

from app.models import DEFAULT_UA, Subscription
from common.parser.parse import subscription_url
from .kit.texts import T
from .kit.widgets import Form, px, scrolled


class _Modal(tk.Toplevel):
    def __init__(self, master, title: str, width: int = 460) -> None:
        super().__init__(master)
        self.title(title)
        self.resizable(False, False)
        self.transient(master)
        frame = ttk.Frame(self, padding=px(12))
        frame.pack(fill="both", expand=True)
        self._body = Form(frame, wrap=px(width - 160))
        self._body.pack(fill="both", expand=True)
        self.minsize(px(width), 1)
        self.geometry(f"+{master.winfo_rootx() + px(120)}+{master.winfo_rooty() + px(90)}")
        self.after(60, self._on_shown)
        self.bind("<Escape>", self._on_cancel)

    def _on_shown(self) -> None:
        try:
            self.grab_set()
            self.focus_force()
        except Exception:  # noqa: BLE001 — окно ещё не отображено
            self.after(60, self._on_shown)

    def _on_cancel(self, _e=None) -> None:
        self.destroy()

    def _field(self, text: str, value: str = "", hint: str = "") -> ttk.Entry:
        e = self._body.field(text, ttk.Entry(self._body), hint)
        e.insert(0, value)
        return e

    def _buttons(self, ok_text: str, on_ok: Callable[[], None]) -> None:
        self._error = self._body.put(ttk.Label(self._body), pady=px(6, 0))
        bar = self._body.put(ttk.Frame(self._body), "e", pady=px(8, 0))
        ttk.Button(bar, text=ok_text, command=on_ok, default="active").pack(side="left", padx=px(0, 6))
        ttk.Button(bar, text=T.dialog.cancel, command=self._on_cancel).pack(side="left")
        self.bind("<Return>", lambda _e: on_ok())


class SubscriptionDialog(_Modal):
    """Добавление/редактирование подписки. on_save получает новую подписку или копию sub с тем же id."""

    def __init__(self, master, on_save: Callable[[Subscription], None], sub: Subscription | None = None) -> None:
        super().__init__(master, T.sub_dialog.title_edit if sub else T.sub_dialog.title_new)
        self._on_save, self._sub = on_save, sub
        self._url = self._field(T.sub_dialog.url, sub.url if sub else "", T.sub_dialog.url_hint)
        self._sub_name = self._field(T.sub_dialog.name, sub.name if sub else "", T.sub_dialog.name_hint)
        self._ua = self._field(T.sub_dialog.ua, sub.user_agent if sub else DEFAULT_UA, T.sub_dialog.ua_hint)
        self._hwid = self._field(T.sub_dialog.hwid, sub.hwid if sub else "", T.sub_dialog.hwid_hint)
        self._body.put(ttk.Button(self._body, text=T.sub_dialog.hwid_generate, command=self._on_generate_hwid),
                       pady=px(4, 0))
        self._buttons(T.dialog.save if sub else T.dialog.add, self._on_ok)
        self._url.focus_set()

    def _on_generate_hwid(self) -> None:
        self._hwid.delete(0, "end")
        self._hwid.insert(0, uuid.uuid4().hex[:16])

    def _on_ok(self) -> None:
        raw = self._url.get().strip()
        url = subscription_url(raw) or (raw if raw.startswith(("http://", "https://")) else "")
        if not url:
            self._error.configure(text=T.sub_dialog.url_error)
            return
        name, ua, hwid = self._sub_name.get().strip(), self._ua.get().strip() or DEFAULT_UA, self._hwid.get().strip()
        if self._sub:
            sub = replace(self._sub, name=name or self._sub.name, url=url, user_agent=ua, hwid=hwid)
        else:
            sub = Subscription(name, url, ua, hwid)
        self._on_save(sub)
        self.destroy()


class LinksDialog(_Modal):
    """Вставка ссылок vless://, vmess://, ss://, trojan:// или xray-JSON."""

    def __init__(self, master, on_add: Callable[[str], int], initial: str = "") -> None:
        super().__init__(master, T.links_dialog.title, width=560)
        self._on_add = on_add
        self._body.put(ttk.Label(self._body, text=T.links_dialog.prompt))
        box, self._input = scrolled(self._body, tk.Text, width=70, height=12, font="TkFixedFont")
        self._body.put(box, "ew")
        self._input.insert("1.0", initial)
        self._buttons(T.dialog.add, self._on_ok)
        self.unbind("<Return>")
        self._input.focus_set()

    def _on_ok(self) -> None:
        n = self._on_add(self._input.get("1.0", "end"))
        if n:
            self.destroy()
        else:
            self._error.configure(text=T.links_dialog.nothing)


class PortDialog(_Modal):
    """on_apply(порт) → '' или текст ошибки, который показывается в диалоге."""

    def __init__(self, master, port: int, on_apply: Callable[[int], str]) -> None:
        super().__init__(master, T.port_dialog.title, width=300)
        self._on_apply = on_apply
        self._port = self._field(T.port_dialog.port, str(port))
        self._buttons(T.port_dialog.apply, self._on_ok)
        self._port.focus_set()
        self._port.select_range(0, "end")

    def _on_ok(self) -> None:
        try:
            port = int(self._port.get())
        except ValueError:
            self._error.configure(text=T.port_dialog.error)
            return
        if err := self._on_apply(port):
            self._error.configure(text=err)
        else:
            self.destroy()
