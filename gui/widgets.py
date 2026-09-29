"""Прокручиваемая область для списков."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from .theme import px, ttk_style


class ScrollFrame(tk.Frame):
    """Вертикальная прокрутка: содержимое кладётся в self.body. Колесо мыши прокручивает ближайшую
    ScrollFrame под курсором."""

    def __init__(self, master, bg: str) -> None:
        super().__init__(master, bg=bg)
        self._canvas = tk.Canvas(self, bg=bg, highlightthickness=0, borderwidth=0, yscrollincrement=px(20))
        bar = ttk.Scrollbar(self, command=self._canvas.yview, style=ttk_style(bg, "Vertical.TScrollbar"))
        self._canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self._canvas.pack(side="left", fill="both", expand=True)
        self.body = tk.Frame(self._canvas, bg=bg)
        item = self._canvas.create_window(0, 0, window=self.body, anchor="nw")
        self.body.bind("<Configure>", lambda _e: self._canvas.configure(scrollregion=self._canvas.bbox(item)))
        self._canvas.bind("<Configure>", lambda e: self._canvas.itemconfigure(item, width=e.width))
        self.bind_all("<MouseWheel>", _on_wheel)

    def _scroll(self, units: int) -> None:
        if self._canvas.yview() != (0.0, 1.0):  # содержимое помещается — иначе canvas сдвинет его вверх
            self._canvas.yview_scroll(units, "units")


def _on_wheel(e) -> None:
    w = e.widget  # строка, если окно создано не через tkinter (выпадающий список Combobox)
    while isinstance(w, tk.Misc) and not isinstance(w, ScrollFrame):
        w = w.master
    if isinstance(w, ScrollFrame):
        w._scroll(-round(e.delta / 40) or (-1 if e.delta > 0 else 1))
