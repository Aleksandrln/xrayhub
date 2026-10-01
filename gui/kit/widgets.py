"""Базовые блоки интерфейса. Фон берётся у родителя, стиль ttk подбирается под него (theme.ttk_style)."""
from __future__ import annotations

import sys
import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from . import icons
from .texts import T
from .theme import BADGE, BORDER, CARD, MUTED, TEXT, font, px, ttk_style

_BUTTONS = {"": "TButton", "accent": "Accent.TButton", "tool": "Toolbutton"}

# Физические коды V/C/X/A (Windows VK / X11). Tk связывает <<Paste>> и др. с keysym латиницы,
# поэтому при русской раскладке Ctrl+V приходит как Ctrl+«м» и ничего не делает.
_EDIT_KEYS = ({86: "<<Paste>>", 67: "<<Copy>>", 88: "<<Cut>>", 65: "<<SelectAll>>"} if sys.platform == "win32"
              else {55: "<<Paste>>", 54: "<<Copy>>", 53: "<<Cut>>", 38: "<<SelectAll>>"})


def _bg(master) -> str:
    return master.cget("bg")


def frame(master, bg: str | None = None, **kw) -> tk.Frame:
    return tk.Frame(master, bg=bg or _bg(master), **kw)


def label(master, text: str = "", size: int = 10, color: str = TEXT, bold: bool = False, **kw) -> tk.Label:
    kw.setdefault("bg", _bg(master))
    return tk.Label(master, text=text, fg=color, font=font(size, "bold" if bold else "normal"), **kw)


def button(master, text: str, command, kind: str = "", icon: str = "", hint: str = "") -> ttk.Button:
    """kind: "" — обычная, "accent" — основное действие, "tool" — без рамки. icon — имя из icons, слева от текста;
    кнопка без текста квадратная. hint — всплывающая подсказка."""
    b = ttk.Button(master, text=text, command=command, style=button_style(_bg(master), kind))
    if icon:
        b.configure(image=icons.icon(icon), **button_look(text))
    if hint:
        tip(b, hint)
    return b


def button_look(text: str) -> dict[str, object]:
    """Опции кнопки со значком под текст: с текстом — значок слева, без — квадратная кнопка-значок."""
    return {"compound": "left", "padding": ""} if text else {"compound": "image", "padding": px(7, 5, 7, 6)}


def button_style(bg: str, kind: str = "") -> str:
    """Стиль ttk кнопки вида kind на поверхности цвета bg."""
    return ttk_style(bg, _BUTTONS[kind])


def tip(widget: tk.Widget, text: str) -> None:
    """Подсказка под виджетом при наведении."""
    _Tip(widget, text)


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
    """Меню у курсора. Пункт — (текст, команда) или (текст, [пункты]) — подменю, "-" — разделитель,
    ложное значение пропускается (`cond and (текст, команда)`)."""
    _build_menu(master, items).tk_popup(*master.winfo_pointerxy())


def _build_menu(master, items: list) -> tk.Menu:
    m = tk.Menu(master, tearoff=False)
    for item in items:
        if item == "-":
            m.add_separator()
        elif item and isinstance(item[1], list):
            m.add_cascade(label=item[0], menu=_build_menu(m, item[1]))
        elif item:
            m.add_command(label=item[0], command=item[1])
    return m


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


def bind_tree(widget: tk.Misc, seq: str, on_event) -> None:
    """Привязка к виджету и всем его потомкам: у Frame с подписями клик приходит в подпись."""
    widget.bind(seq, on_event, add="+")
    for child in widget.winfo_children():
        bind_tree(child, seq, on_event)


def tag_tree(widget: tk.Misc, tag: str) -> None:
    """Тег привязок виджету и всем потомкам, сразу после собственного: для сотен одинаковых компонентов
    (строк списка) — один `bind_class(tag, …)` вместо bind на каждом виджете, компонент — `owner(e.widget, cls)`.
    Собственная привязка виджета с "break" перекрывает тег."""
    own, *rest = widget.bindtags()
    widget.bindtags((own, tag, *rest))
    for child in widget.winfo_children():
        tag_tree(child, tag)


def owner[W: tk.Misc](widget, cls: type[W]) -> W | None:
    """widget или ближайший его предок типа cls. widget — строка у окон, созданных не через tkinter."""
    while widget is not None and not isinstance(widget, cls):
        widget = getattr(widget, "master", None)
    return widget


class _Tip:
    def __init__(self, widget: tk.Widget, text: str) -> None:
        self._widget, self._text = widget, text
        self._win: tk.Toplevel | None = None
        self._job = None
        widget.bind("<Enter>", self.on_enter, add="+")
        widget.bind("<Leave>", self.on_leave, add="+")
        widget.bind("<ButtonPress>", self.on_leave, add="+")

    def on_enter(self, _e=None) -> None:
        self._job = self._widget.after(500, self.on_show)

    def on_show(self) -> None:
        w = self._widget
        self._job = None
        self._win = tk.Toplevel(w, bg=BORDER)
        self._win.overrideredirect(True)
        label(self._win, self._text, 9, bg=BADGE, padx=px(8), pady=px(4)).pack(padx=1, pady=1)
        self._win.geometry(f"+{w.winfo_rootx()}+{w.winfo_rooty() + w.winfo_height() + px(4)}")

    def on_leave(self, _e=None) -> None:
        if self._job:
            self._widget.after_cancel(self._job)
            self._job = None
        if self._win:
            self._win.destroy()
            self._win = None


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
            label(self, hint, 9, MUTED).grid(row=self._row + 1, column=1, sticky="w", pady=px(0, 6))
            self._row += 2
        else:
            self.put(self.note(text))
            self.put(widget, sticky, pady=px(2, 0 if hint else 8))
            if hint:
                self.put(self.note(hint, 9, MUTED), pady=px(0, 8))
        return widget

    def note(self, text: str = "", size: int = 10, color: str = TEXT) -> tk.Label:
        return label(self, text, size, color, anchor="w", justify="left", wraplength=self._wrap)

    def put(self, widget: tk.Widget, sticky: str = "w", **grid) -> tk.Widget:
        """Виджет на всю ширину следующей строкой."""
        widget.grid(row=self._row, column=0, columnspan=2, sticky=sticky, **grid)
        self._row += 1
        return widget


class Line(tk.Label):
    """Однострочная подпись на всю отведённую ширину (pack fill="x" / grid sticky="ew"): не влезающий текст
    обрезается с «…». Размер не зависит от текста, поэтому соседние виджеты не сдвигаются."""

    def __init__(self, master, text: str = "", size: int = 10, color: str = TEXT, bold: bool = False) -> None:
        super().__init__(master, fg=color, bg=_bg(master), font=font(size, "bold" if bold else "normal"),
                         anchor="w", width=1, borderwidth=0, padx=0)
        self._full, self._color = "", color
        self.bind("<Configure>", self._on_resize)
        self.show(text)

    def show(self, text: str, color: str | None = None) -> None:
        """Тот же текст и цвет — без обращений к Tk."""
        if color and color != self._color:
            self._color = color
            self.configure(fg=color)
        if text != self._full:
            self._full = text
            self._fit(self.winfo_width())

    def _fit(self, width: int) -> None:
        text = self._full
        if width > 1 and self._measure(text) > width:
            while text and self._measure(text + "…") > width:
                text = text[:-1]
            text = text.rstrip() + "…"
        self.configure(text=text)

    def _measure(self, text: str) -> int:
        return int(self.tk.call("font", "measure", self["font"], text))

    def _on_resize(self, e) -> None:
        self._fit(e.width)


class Box(tk.Frame):
    """Рамка с подписью на верхней линии (как fieldset). Содержимое — в body."""

    def __init__(self, master, title: str) -> None:
        super().__init__(master, bg=_bg(master))
        self._title = label(self, title, 9, MUTED, bold=True, padx=px(6))
        half = self._title.winfo_reqheight() // 2
        self.body = frame(self, highlightthickness=px(1))
        self.body.pack(fill="both", expand=True, pady=(half, 0))
        frame(self.body, height=half).pack(fill="x")  # содержимое ниже подписи
        self._title.place(x=px(10), y=0)
        self._title.lift()  # поверх линии рамки
        self._look = ()
        self.show(MUTED, BORDER)

    def show(self, color: str, border: str, title: str | None = None) -> None:
        """Цвет подписи и линии рамки; title — новая подпись."""
        if (look := (color, border, title)) == self._look:
            return
        self._look = look
        self._title.configure(fg=color, **({} if title is None else {"text": title}))
        self.body.configure(highlightbackground=border, highlightcolor=border)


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


class Table(tk.Frame):
    """Таблица (ttk.Treeview без колонки дерева) с вертикальной прокруткой: self.tree.
    columns — (ключ, заголовок, ширина в px при 96 dpi); последняя колонка растягивается."""

    def __init__(self, master, columns: list[tuple[str, str, int]], **kw) -> None:
        super().__init__(master, bg=_bg(master))
        self.tree = ttk.Treeview(self, columns=[c[0] for c in columns], show="headings", **kw)
        for i, (key, caption, width) in enumerate(columns):
            last = i == len(columns) - 1
            self.tree.heading(key, text=caption, anchor="w")
            self.tree.column(key, width=px(width), minwidth=px(40), stretch=last, anchor="w")
        ys = _scrollbar(self, "vertical", self.tree.yview)
        ys.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=ys.set)
        self.tree.pack(side="left", fill="both", expand=True)


class ScrollFrame(tk.Frame):
    """Вертикальная прокрутка: содержимое кладётся в self.body. Колесо мыши прокручивает ближайшую
    ScrollFrame под курсором. watch — для ленивых списков: вызов после смены видимой области."""

    def __init__(self, master, bg: str | None = None) -> None:
        super().__init__(master, bg=bg or _bg(master))
        self._canvas = tk.Canvas(self, bg=self["bg"], highlightthickness=0, borderwidth=0, yscrollincrement=px(20))
        self._bar = _scrollbar(self, "vertical", self._canvas.yview)
        self._canvas.configure(yscrollcommand=self._on_yview)
        self._watchers: list[Callable[[], object]] = []
        self._view_job = None
        self._bar.pack(side="right", fill="y")
        self._canvas.pack(side="left", fill="both", expand=True)
        self.body = frame(self._canvas)
        self._item = self._canvas.create_window(0, 0, window=self.body, anchor="nw")
        self.body.bind("<Configure>", self._on_body_resize)
        self._canvas.bind("<Configure>", self._on_canvas_resize)
        self.bind_all("<MouseWheel>", _on_wheel)

    def watch(self, func: Callable[[], object]) -> None:
        """func() после прокрутки, смены размера или содержимого, не чаще раза за проход очереди Tk."""
        self._watchers.append(func)

    def view(self) -> tuple[int, int]:
        """Видимая область: верх и низ в координатах body."""
        top = round(self._canvas.canvasy(0))
        return top, top + self._canvas.winfo_height()

    def _on_yview(self, first: str, last: str) -> None:
        self._bar.set(first, last)
        if self._watchers and not self._view_job:
            self._view_job = self.after_idle(self._on_view)

    def _on_view(self) -> None:
        self._view_job = None
        for func in self._watchers:
            func()

    def _on_body_resize(self, _e) -> None:
        self._canvas.configure(scrollregion=self._canvas.bbox(self._item))

    def _on_canvas_resize(self, e) -> None:
        self._canvas.itemconfigure(self._item, width=e.width)

    def _scroll(self, units: int) -> None:
        if self._canvas.yview() != (0.0, 1.0):  # содержимое помещается — иначе canvas сдвинет его вверх
            self._canvas.yview_scroll(units, "units")


def _on_wheel(e) -> None:
    w = e.widget  # строка, если окно создано не через tkinter (выпадающий список Combobox)
    while isinstance(w, tk.Misc) and not isinstance(w, ScrollFrame):
        w = w.master
    if isinstance(w, ScrollFrame):
        w._scroll(-round(e.delta / 40) or (-1 if e.delta > 0 else 1))
