"""Страница «Лог»: вывод ядра и сообщения приложения."""
from __future__ import annotations

import tkinter as tk

from gui.kit.texts import T
from gui.kit.theme import BG, px
from gui.kit.widgets import TextBox, header

_LOG_LIMIT = 3000


class LogPage(tk.Frame):
    def __init__(self, master) -> None:
        super().__init__(master, bg=BG)
        self._build()

    def _build(self) -> None:
        header(self, T.log.title, (T.log.clear, self._on_clear)).pack(fill="x", padx=px(18), pady=px(16, 10))
        box = TextBox(self, wrap="none", state="disabled")
        box.pack(fill="both", expand=True, padx=px(18), pady=px(0, 18))
        self._lines = box.text

    def append(self, line: str) -> None:
        self._lines.configure(state="normal")
        self._lines.insert("end", line + "\n")
        count = int(self._lines.index("end-1c").split(".")[0])
        if count > _LOG_LIMIT:
            self._lines.delete("1.0", f"{count - _LOG_LIMIT}.0")
        self._lines.see("end")
        self._lines.configure(state="disabled")

    # --- обработчики ---

    def _on_clear(self) -> None:
        self._lines.configure(state="normal")
        self._lines.delete("1.0", "end")
        self._lines.configure(state="disabled")
