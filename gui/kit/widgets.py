"""Масштаб под DPI и общие блоки на стандартных виджетах ttk (на Windows — тема vista, нативные контролы)."""
from __future__ import annotations

import sys
import tkinter as tk
from tkinter import font as tkfont, ttk

from .texts import T

_scale = 1.0

# Физические коды V/C/X/A (Windows VK / X11). Tk связывает <<Paste>> и др. с keysym латиницы,
# поэтому при русской раскладке Ctrl+V приходит как Ctrl+«м» и ничего не делает.
_EDIT_KEYS = ({86: "<<Paste>>", 67: "<<Copy>>", 88: "<<Cut>>", 65: "<<SelectAll>>"} if sys.platform == "win32"
              else {55: "<<Paste>>", 54: "<<Copy>>", 53: "<<Cut>>", 38: "<<SelectAll>>"})


def px(*values: int) -> int | tuple[int, ...]:
    """Размеры макета (пиксели при 96 dpi) → пиксели экрана. Шрифты в пунктах Tk масштабирует сам."""
    out = tuple(round(v * _scale) for v in values)
    return out[0] if len(out) == 1 else out


def setup(root: tk.Tk) -> None:
    """Масштаб и стиль списков «List.Treeview»: строки в две строки текста (высота строк Treeview
    сама не растёт ни под DPI, ни под текст). Вызывать до создания виджетов."""
    global _scale
    _scale = root.winfo_fpixels("1i") / 96
    line = tkfont.nametofont("TkDefaultFont", root).metrics("linespace")
    ttk.Style(root).configure("List.Treeview", rowheight=2 * line + px(12))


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


def edit_bindings(root: tk.Misc) -> None:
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


def toolbar(master, *buttons: tuple[str, object]) -> ttk.Frame:
    """Ряд кнопок слева направо. Кнопка — (текст, команда)."""
    bar = ttk.Frame(master)
    for text, command in buttons:
        ttk.Button(bar, text=text, command=command).pack(side="left", padx=px(0, 6))
    return bar


def scrolled(master, widget_cls, **kw) -> tuple[ttk.Frame, tk.Widget]:
    """Виджет с вертикальной прокруткой (Treeview, Text). Text при wrap="none" — и с горизонтальной."""
    box = ttk.Frame(master)
    w = widget_cls(box, **kw)
    ys = ttk.Scrollbar(box, orient="vertical", command=w.yview)
    w.configure(yscrollcommand=ys.set)
    ys.pack(side="right", fill="y")
    if kw.get("wrap") == "none":
        xs = ttk.Scrollbar(box, orient="horizontal", command=w.xview)
        w.configure(xscrollcommand=xs.set)
        xs.pack(side="bottom", fill="x")
    w.pack(side="left", fill="both", expand=True)
    return box, w


class Form(ttk.Frame):
    """Строки «подпись | виджет» в grid, подсказка под виджетом. Виджеты создаются с формой в качестве
    родителя. wrap — ширина переноса подсказок."""

    def __init__(self, master, wrap: int, **kw) -> None:
        super().__init__(master, **kw)
        self._wrap, self._row = wrap, 0
        self.grid_columnconfigure(1, weight=1)

    def field(self, text: str, widget: tk.Widget, hint: str = "", stretch: bool = True) -> tk.Widget:
        ttk.Label(self, text=text).grid(row=self._row, column=0, sticky="nw", padx=px(0, 12), pady=px(4, 0))
        widget.grid(row=self._row, column=1, sticky="ew" if stretch else "w", pady=px(2, 0))
        if hint:
            self._row += 1
            ttk.Label(self, text=hint, wraplength=self._wrap, justify="left").grid(
                row=self._row, column=1, sticky="w")
        self._row += 1
        return widget

    def put(self, widget: tk.Widget, sticky: str = "w", **grid) -> tk.Widget:
        """Виджет на всю ширину следующей строкой."""
        widget.grid(row=self._row, column=0, columnspan=2, sticky=sticky, **grid)
        self._row += 1
        return widget
