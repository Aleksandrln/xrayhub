"""Модальные диалоги."""
from __future__ import annotations

import uuid
from typing import Callable

import customtkinter as ctk

from xrayhub.servers.links import subscription_url
from xrayhub.servers.subscription import DEFAULT_UA, Subscription
from .theme import ACCENT, ACCENT_HOVER, MUTED, PANEL, RED, font


class _Modal(ctk.CTkToplevel):
    def __init__(self, master, title: str, width: int = 460) -> None:
        super().__init__(master, fg_color=PANEL)
        self.title(title)
        self.resizable(False, False)
        self.transient(master)
        self._body = ctk.CTkFrame(self, fg_color="transparent")
        self._body.pack(fill="both", expand=True, padx=18, pady=16)
        self._body.grid_columnconfigure(0, weight=1)
        self.geometry(f"{width}x10+{master.winfo_rootx() + 120}+{master.winfo_rooty() + 90}")
        self.after(60, self._grab)
        self.bind("<Escape>", lambda _e: self.destroy())

    def _grab(self) -> None:
        try:
            self.grab_set()
            self.focus_force()
        except Exception:  # noqa: BLE001 — окно ещё не отображено
            self.after(60, self._grab)

    def _field(self, row: int, label: str, value: str = "", hint: str = "") -> ctk.CTkEntry:
        ctk.CTkLabel(self._body, text=label, font=font(10), anchor="w").grid(row=row * 3, column=0, sticky="w")
        e = ctk.CTkEntry(self._body, height=32, font=font(10))
        e.insert(0, value)
        e.grid(row=row * 3 + 1, column=0, sticky="ew", pady=(2, 0))
        ctk.CTkLabel(self._body, text=hint, font=font(8), text_color=MUTED, anchor="w", justify="left",
                     wraplength=410, height=14 if hint else 6).grid(row=row * 3 + 2, column=0, sticky="w", pady=(0, 6))
        return e

    def _buttons(self, row: int, ok_text: str, on_ok: Callable[[], None]) -> ctk.CTkLabel:
        self._error = ctk.CTkLabel(self._body, text="", text_color=RED, font=font(9), anchor="w")
        self._error.grid(row=row, column=0, sticky="w", pady=(4, 0))
        bar = ctk.CTkFrame(self._body, fg_color="transparent")
        bar.grid(row=row + 1, column=0, sticky="e", pady=(8, 0))
        ctk.CTkButton(bar, text="Отмена", width=96, fg_color="transparent", border_width=1,
                      command=self.destroy).pack(side="left", padx=(0, 8))
        ctk.CTkButton(bar, text=ok_text, width=120, fg_color=ACCENT, hover_color=ACCENT_HOVER,
                      command=on_ok).pack(side="left")
        self.bind("<Return>", lambda _e: on_ok())
        # подогнать высоту под содержимое (CTkToplevel.geometry не принимает пустую строку)
        self.after(10, lambda: self.tk.call("wm", "geometry", self._w, ""))
        return self._error


class SubscriptionDialog(_Modal):
    """Добавление/редактирование подписки. on_save(name, url, ua, hwid)."""

    def __init__(self, master, on_save: Callable[[str, str, str, str], None], sub: Subscription | None = None) -> None:
        super().__init__(master, "Подписка" if sub else "Новая подписка")
        self._on_save = on_save
        self._url = self._field(0, "Ссылка на подписку", sub.url if sub else "",
                                "https://… или happ://add/https://… из панели (Remnawave, Marzban и т.п.)")
        self._sub_name = self._field(1, "Название", sub.name if sub else "", "Пусто — возьмётся домен")
        self._ua = self._field(2, "User-Agent", sub.user_agent if sub else DEFAULT_UA,
                               "От него зависит формат ответа панели. Happ/… — обычно xray-JSON "
                               "с Auto-балансировщиками; v2rayN/… — список ссылок.")
        self._hwid = self._field(3, "HWID (необязательно)", sub.hwid if sub else "",
                                 "Нужен, если в панели включён лимит устройств. Отправляется в заголовке x-hwid.")
        ctk.CTkButton(self._body, text="Сгенерировать HWID", width=150, height=26, fg_color="transparent",
                      border_width=1, font=font(9),
                      command=lambda: (self._hwid.delete(0, "end"), self._hwid.insert(0, uuid.uuid4().hex[:16]))
                      ).grid(row=12, column=0, sticky="w")
        self._buttons(13, "Сохранить" if sub else "Добавить", self._ok)
        self._url.focus_set()

    def _ok(self) -> None:
        raw = self._url.get().strip()
        url = subscription_url(raw) or (raw if raw.startswith(("http://", "https://")) else "")
        if not url:
            self._error.configure(text="Нужна ссылка вида https://… или happ://add/https://…")
            return
        self._on_save(self._sub_name.get().strip(), url, self._ua.get().strip() or DEFAULT_UA, self._hwid.get().strip())
        self.destroy()


class LinksDialog(_Modal):
    """Вставка ссылок vless://, vmess://, ss://, trojan:// или xray-JSON."""

    def __init__(self, master, on_add: Callable[[str], int], initial: str = "") -> None:
        super().__init__(master, "Добавить серверы", width=560)
        self._on_add = on_add
        ctk.CTkLabel(self._body, text="Ссылки (по одной на строку), base64 подписки, xray-JSON или URL подписок",
                     font=font(10), anchor="w").grid(row=0, column=0, sticky="w")
        self._input = ctk.CTkTextbox(self._body, height=220, font=("Consolas", 10))
        self._input.grid(row=1, column=0, sticky="nsew", pady=(4, 0))
        self._input.insert("1.0", initial)
        self._buttons(2, "Добавить", self._ok)
        self.unbind("<Return>")
        self._input.focus_set()

    def _ok(self) -> None:
        n = self._on_add(self._input.get("1.0", "end"))
        if n:
            self.destroy()
        else:
            self._error.configure(text="Новых серверов не найдено")


class PortDialog(_Modal):
    def __init__(self, master, port: int, on_ok: Callable[[int], str]) -> None:
        super().__init__(master, "Порт", width=300)
        self._on_ok = on_ok
        self._port = self._field(0, "Локальный порт (SOCKS5 + HTTP)", str(port))
        self._buttons(1, "Применить", self._ok)
        self._port.focus_set()
        self._port.select_range(0, "end")

    def _ok(self) -> None:
        try:
            port = int(self._port.get())
        except ValueError:
            self._error.configure(text="Нужно число")
            return
        if err := self._on_ok(port):
            self._error.configure(text=err)
        else:
            self.destroy()
