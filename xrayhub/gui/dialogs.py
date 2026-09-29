"""Модальные диалоги."""
from __future__ import annotations

import uuid
from typing import Callable

import customtkinter as ctk

from ..subscription import DEFAULT_UA, Subscription
from .theme import ACCENT, ACCENT_HOVER, MUTED, PANEL, RED, font


class _Modal(ctk.CTkToplevel):
    def __init__(self, master, title: str, width: int = 460) -> None:
        super().__init__(master, fg_color=PANEL)
        self.title(title)
        self.resizable(False, False)
        self.transient(master)
        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.body.pack(fill="both", expand=True, padx=18, pady=16)
        self.body.grid_columnconfigure(0, weight=1)
        self.geometry(f"{width}x10+{master.winfo_rootx() + 120}+{master.winfo_rooty() + 90}")
        self.after(60, self._grab)
        self.bind("<Escape>", lambda _e: self.destroy())

    def _grab(self) -> None:
        try:
            self.grab_set()
            self.focus_force()
        except Exception:  # noqa: BLE001 — окно ещё не отображено
            self.after(60, self._grab)

    def field(self, row: int, label: str, value: str = "", hint: str = "") -> ctk.CTkEntry:
        ctk.CTkLabel(self.body, text=label, font=font(10), anchor="w").grid(row=row * 3, column=0, sticky="w")
        e = ctk.CTkEntry(self.body, height=32, font=font(10))
        e.insert(0, value)
        e.grid(row=row * 3 + 1, column=0, sticky="ew", pady=(2, 0))
        ctk.CTkLabel(self.body, text=hint, font=font(8), text_color=MUTED, anchor="w", justify="left",
                     wraplength=410, height=14 if hint else 6).grid(row=row * 3 + 2, column=0, sticky="w", pady=(0, 6))
        return e

    def buttons(self, row: int, ok_text: str, on_ok: Callable[[], None]) -> ctk.CTkLabel:
        self.error = ctk.CTkLabel(self.body, text="", text_color=RED, font=font(9), anchor="w")
        self.error.grid(row=row, column=0, sticky="w", pady=(4, 0))
        bar = ctk.CTkFrame(self.body, fg_color="transparent")
        bar.grid(row=row + 1, column=0, sticky="e", pady=(8, 0))
        ctk.CTkButton(bar, text="Отмена", width=96, fg_color="transparent", border_width=1,
                      command=self.destroy).pack(side="left", padx=(0, 8))
        ctk.CTkButton(bar, text=ok_text, width=120, fg_color=ACCENT, hover_color=ACCENT_HOVER,
                      command=on_ok).pack(side="left")
        self.bind("<Return>", lambda _e: on_ok())
        # подогнать высоту под содержимое (CTkToplevel.geometry не принимает пустую строку)
        self.after(10, lambda: self.tk.call("wm", "geometry", self._w, ""))
        return self.error


class SubscriptionDialog(_Modal):
    """Добавление/редактирование подписки. on_save(name, url, ua, hwid)."""

    def __init__(self, master, on_save: Callable[[str, str, str, str], None], sub: Subscription | None = None):
        super().__init__(master, "Подписка" if sub else "Новая подписка")
        self.on_save = on_save
        self.url = self.field(0, "Ссылка на подписку", sub.url if sub else "",
                              "https://… из панели (Remnawave, Marzban и т.п.)")
        self.name = self.field(1, "Название", sub.name if sub else "", "Пусто — возьмётся домен")
        self.ua = self.field(2, "User-Agent", sub.user_agent if sub else DEFAULT_UA,
                             "От него зависит формат ответа панели. Happ/… — обычно xray-JSON с Auto-балансировщиками; "
                             "v2rayN/… — список ссылок.")
        self.hwid = self.field(3, "HWID (необязательно)", sub.hwid if sub else "",
                               "Нужен, если в панели включён лимит устройств. Отправляется в заголовке x-hwid.")
        ctk.CTkButton(self.body, text="Сгенерировать HWID", width=150, height=26, fg_color="transparent",
                      border_width=1, font=font(9),
                      command=lambda: (self.hwid.delete(0, "end"), self.hwid.insert(0, uuid.uuid4().hex[:16]))
                      ).grid(row=12, column=0, sticky="w")
        self.buttons(13, "Сохранить" if sub else "Добавить", self._ok)
        self.url.focus_set()

    def _ok(self) -> None:
        url = self.url.get().strip()
        if not url.startswith(("http://", "https://")):
            self.error.configure(text="Ссылка должна начинаться с http:// или https://")
            return
        self.on_save(self.name.get().strip(), url, self.ua.get().strip() or DEFAULT_UA, self.hwid.get().strip())
        self.destroy()


class LinksDialog(_Modal):
    """Вставка ссылок vless://, vmess://, ss://, trojan:// или xray-JSON."""

    def __init__(self, master, on_add: Callable[[str], int], initial: str = ""):
        super().__init__(master, "Добавить серверы", width=560)
        self.on_add = on_add
        ctk.CTkLabel(self.body, text="Ссылки (по одной на строку), base64 подписки или xray-JSON",
                     font=font(10), anchor="w").grid(row=0, column=0, sticky="w")
        self.text = ctk.CTkTextbox(self.body, height=220, font=("Consolas", 10))
        self.text.grid(row=1, column=0, sticky="nsew", pady=(4, 0))
        self.text.insert("1.0", initial)
        self.buttons(2, "Добавить", self._ok)
        self.unbind("<Return>")
        self.text.focus_set()

    def _ok(self) -> None:
        n = self.on_add(self.text.get("1.0", "end"))
        if n:
            self.destroy()
        else:
            self.error.configure(text="Новых серверов не найдено")


class PortDialog(_Modal):
    def __init__(self, master, port: int, on_ok: Callable[[int], str]):
        super().__init__(master, "Порт", width=300)
        self.on_ok = on_ok
        self.port = self.field(0, "Локальный порт (SOCKS5 + HTTP)", str(port))
        self.buttons(1, "Применить", self._ok)
        self.port.focus_set()
        self.port.select_range(0, "end")

    def _ok(self) -> None:
        try:
            port = int(self.port.get())
        except ValueError:
            self.error.configure(text="Нужно число")
            return
        if err := self.on_ok(port):
            self.error.configure(text=err)
        else:
            self.destroy()
