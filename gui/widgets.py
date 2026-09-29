"""Базовые блоки интерфейса. Фон берётся у родителя, стиль ttk подбирается под него (theme.ttk_style)."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from .theme import CARD, MUTED, TEXT, font, px, ttk_style

_BUTTONS = {"": "TButton", "accent": "Accent.TButton", "tool": "Toolbutton"}


def _bg(master) -> str:
    return master.cget("bg")


def frame(master, bg: str | None = None, **kw) -> tk.Frame:
    return tk.Frame(master, bg=bg or _bg(master), **kw)


def label(master, text: str = "", size: int = 10, color: str = TEXT, bold: bool = False, **kw) -> tk.Label:
    kw.setdefault("bg", _bg(master))
    return tk.Label(master, text=text, fg=color, font=font(size, "bold" if bold else "normal"), **kw)


def button(master, text: str, command, kind: str = "") -> ttk.Button:
    """kind: "" — обычная, "accent" — основное действие, "tool" — без рамки."""
    return ttk.Button(master, text=text, command=command, style=ttk_style(_bg(master), _BUTTONS[kind]))


def entry(master, value: str = "", size: int = 10, **kw) -> ttk.Entry:
    e = ttk.Entry(master, style=ttk_style(_bg(master), "TEntry"), font=font(size), **kw)
    e.insert(0, value)
    return e


def switch(master, variable: tk.BooleanVar, command=None) -> ttk.Checkbutton:
    return ttk.Checkbutton(master, variable=variable, command=command,
                           style=ttk_style(_bg(master), "Switch.TCheckbutton"))


def combo(master, values: list[str], variable: tk.StringVar, **kw) -> ttk.Combobox:
    return ttk.Combobox(master, values=values, textvariable=variable, state="readonly",
                        style=ttk_style(_bg(master), "TCombobox"), **kw)


def header(master, title: str, *buttons: tuple) -> tk.Frame:
    """Название слева, кнопки справа в порядке слева направо. Кнопка — аргументы button() без master."""
    bar = frame(master)
    label(bar, title, 16, bold=True).pack(side="left")
    for i, args in enumerate(reversed(buttons)):
        button(bar, *args).pack(side="right", padx=(0, px(6) if i else 0))
    return bar


def popup(master, items: list) -> None:
    """Меню у курсора. Пункт — (текст, команда), "-" — разделитель, ложное значение пропускается
    (`cond and (текст, команда)`)."""
    m = tk.Menu(master, tearoff=False)
    for item in items:
        if item == "-":
            m.add_separator()
        elif item:
            m.add_command(label=item[0], command=item[1])
    m.tk_popup(*master.winfo_pointerxy())


def bind_tree(widget: tk.Misc, seq: str, fn) -> None:
    """Привязка к виджету и всем его потомкам: у Frame с подписями клик приходит в подпись."""
    widget.bind(seq, fn, add="+")
    for child in widget.winfo_children():
        bind_tree(child, seq, fn)


def _scrollbar(master, orient: str, command) -> ttk.Scrollbar:
    return ttk.Scrollbar(master, orient=orient, command=command,
                         style=ttk_style(_bg(master), f"{orient.title()}.TScrollbar"))


class Form(tk.Frame):
    """Строки «подпись, виджет, подсказка» в grid. Виджеты создаются с формой в качестве родителя.
    inline — подпись слева от виджета, иначе над ним; wrap — ширина переноса подписей."""

    def __init__(self, master, inline: bool = False, wrap: int = 0, bg: str | None = None) -> None:
        super().__init__(master, bg=bg or _bg(master))
        self._inline, self._wrap, self._row = inline, wrap, 0
        self.grid_columnconfigure(1 if inline else 0, weight=1)
        if inline:
            self.configure(padx=px(14), pady=px(6))

    def field(self, text: str, widget: tk.Widget, hint: str = "", stretch: bool = True) -> tk.Widget:
        sticky = "ew" if stretch else "w"
        if self._inline:
            label(self, text).grid(row=self._row, column=0, sticky="w", padx=(0, px(20)), pady=px(6, 0))
            widget.grid(row=self._row, column=1, sticky=sticky, pady=px(6, 0))
            label(self, hint, 8, MUTED).grid(row=self._row + 1, column=1, sticky="w", pady=px(0, 6))
            self._row += 2
        else:
            self.put(self.note(text))
            self.put(widget, sticky, pady=px(2, 0 if hint else 8))
            if hint:
                self.put(self.note(hint, 8, MUTED), pady=px(0, 8))
        return widget

    def note(self, text: str = "", size: int = 10, color: str = TEXT) -> tk.Label:
        return label(self, text, size, color, anchor="w", justify="left", wraplength=self._wrap)

    def put(self, widget: tk.Widget, sticky: str = "w", **grid) -> tk.Widget:
        """Виджет на всю ширину следующей строкой."""
        widget.grid(row=self._row, column=0, columnspan=2, sticky=sticky, **grid)
        self._row += 1
        return widget


class TextBox(tk.Frame):
    """Многострочный текст с прокруткой по вертикали, при wrap="none" — и по горизонтали."""

    def __init__(self, master, bg: str = CARD, **kw) -> None:
        super().__init__(master, bg=bg)
        kw.setdefault("font", ("Consolas", 10))
        self.text = tk.Text(self, bg=bg, fg=TEXT, insertbackground=TEXT, borderwidth=0, highlightthickness=0,
                            padx=px(8), pady=px(6), **kw)
        ys = _scrollbar(self, "vertical", self.text.yview)
        ys.pack(side="right", fill="y")
        self.text.configure(yscrollcommand=ys.set)
        if kw.get("wrap") == "none":
            xs = _scrollbar(self, "horizontal", self.text.xview)
            xs.pack(side="bottom", fill="x")
            self.text.configure(xscrollcommand=xs.set)
        self.text.pack(side="left", fill="both", expand=True)


class ScrollFrame(tk.Frame):
    """Вертикальная прокрутка: содержимое кладётся в self.body. Колесо мыши прокручивает ближайшую
    ScrollFrame под курсором."""

    def __init__(self, master, bg: str | None = None) -> None:
        super().__init__(master, bg=bg or _bg(master))
        self._canvas = tk.Canvas(self, bg=self["bg"], highlightthickness=0, borderwidth=0, yscrollincrement=px(20))
        bar = _scrollbar(self, "vertical", self._canvas.yview)
        self._canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self._canvas.pack(side="left", fill="both", expand=True)
        self.body = frame(self._canvas)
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
