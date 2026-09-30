"""Страница «Лог»: вывод ядра и сообщения приложения."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from gui.kit.texts import T
from gui.kit.widgets import px, scrolled, toolbar

_LOG_LIMIT = 3000


class LogPage(ttk.Frame):
    def __init__(self, master) -> None:
        super().__init__(master)
        self._build()

    def _build(self) -> None:
        toolbar(self, (T.log.clear, self._on_clear)).pack(fill="x", pady=px(0, 6))
        box, self._lines = scrolled(self, tk.Text, wrap="none", state="disabled", font="TkFixedFont")
        box.pack(fill="both", expand=True)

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
