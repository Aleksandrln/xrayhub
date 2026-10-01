"""Renderer: узлы и виджеты по секциям elements.py. Владельца не знает: данные получает в refresh узла,
нажатия отдаёт в on_callback — Updater (update.py). Устройство — gui/layout/RENDERER.md."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Callable

from magic_filter import MagicFilter

from .cache import Cache
from .elements import Button, Col, Fmt, Font, Pad, Row, Text, View
from .theme import TEXT, font, px
from .widgets import button, button_look, button_style, frame, label


class _Fields:
    """Подстановка в Fmt: указанные значения, затем поля данных."""

    def __init__(self, fmt: Fmt, data: object) -> None:
        self.fmt, self.data = fmt, data

    def __getitem__(self, key: str) -> object:
        if key in self.fmt.values:
            return resolve(self.fmt.values[key], self.data)
        return getattr(self.data, key)


def resolve(value: object, data: object) -> object:
    """Значение секции по данным: литерал, D.x, Fmt."""
    if isinstance(value, MagicFilter):
        return value.resolve(data)
    if isinstance(value, Fmt):
        return value.template.format_map(_Fields(value, data))
    return value


def _pad(p: Pad | None) -> tuple[tuple[int, int], tuple[int, int]]:
    """Pad → ((слева, справа), (сверху, снизу)) в пикселях экрана."""
    if p is None:
        return (0, 0), (0, 0)
    x, y = (v if isinstance(v, tuple) else (v, v) for v in (p.x, p.y))
    return px(*x), px(*y)


def _font(f: Font | None) -> tuple:
    return font(f.size or 10, "bold" if f.bold else "normal") if f else font()


class _Node:
    """Показанная секция: виджет, дети и свойства прошлой отрисовки (cache). Тип узла задаёт create и props,
    configure получает только изменённые свойства. bg без style — фон родителя."""

    def __init__(self, r: Renderer, section, master) -> None:
        self.section, self.children, self.cache = section, [], Cache()
        self.widget = self.create(r, master)

    def create(self, r: Renderer, master) -> tk.Widget:
        return frame(master)

    def props(self, style: dict[str, object], data: object) -> dict[str, object]:
        return {"bg": style["bg"]}

    def refresh(self, data: object, bg: str | None = None) -> None:
        """bg — фон родителя; у корня — фон виджета, в который он встроен."""
        style = {k: resolve(v, data) for k, v in self.section.style.items()}
        style["bg"] = style.get("bg") or bg or self.widget.master.cget("bg")
        self.cache.set(self.widget, **self.props(style, data))
        for child in self.children:
            child.refresh(data, style["bg"])


class _ColNode(_Node):
    """Дети в grid по оси сверху вниз: ребёнок i — в ячейке 2i+1, между детьми — ячейки gap, по краям — p
    (пустые ячейки с minsize: «fill» делят остаток поровну, отступы в их ширину не входят)."""
    row = False

    def place(self, children: list[_Node]) -> None:
        style, w = self.section.style, self.widget
        (left, right), (top, bottom) = _pad(style.get("p"))
        gap = px(style.get("gap", 0))
        along, across = (w.columnconfigure, w.rowconfigure) if self.row else (w.rowconfigure, w.columnconfigure)
        along(0, minsize=left if self.row else top)
        along(2 * len(children), minsize=right if self.row else bottom)
        across(0, minsize=top if self.row else left)
        across(2, minsize=bottom if self.row else right)
        across(1, weight=1)
        for i, child in enumerate(children):
            cell, cs = 2 * i + 1, child.section.style
            if i:
                along(cell - 1, minsize=gap)
            (ml, mr), (mt, mb) = _pad(cs.get("m"))
            sticky = ("ew" if self.row else "ns") + _ACROSS[self.row][cs.get("self", style.get("align", "stretch"))]
            pos = {"row": 1, "column": cell} if self.row else {"row": cell, "column": 1}
            child.widget.grid(**pos, sticky=sticky, padx=(ml, mr), pady=(mt, mb))
            if (size := cs.get("size")) == "fill":
                along(cell, weight=1, uniform="fill")
            elif size is not None:
                along(cell, minsize=px(size))


class _RowNode(_ColNode):
    row = True


# Положение поперёк оси контейнера: align контейнера или self ребёнка → sticky grid.
_ACROSS = {False: {"start": "w", "center": "", "end": "e", "stretch": "ew"},
           True: {"start": "n", "center": "", "end": "s", "stretch": "ns"}}


class _TextNode(_Node):
    def create(self, r: Renderer, master) -> tk.Widget:
        return label(master, anchor="w")

    def props(self, style: dict[str, object], data: object) -> dict[str, object]:
        """p у текста — padx/pady метки: одно число по оси."""
        (left, right), (top, bottom) = _pad(style.get("p"))
        if left != right or top != bottom:
            raise ValueError(f"{type(self.section).__name__}: p текста — одно число по оси")
        text = str(resolve(self.section.value[0], data)) if self.section.value else ""
        return {"text": text, "bg": style["bg"], "fg": style.get("color") or TEXT, "font": _font(style.get("font")),
                "padx": left, "pady": top}


class _ButtonNode(_Node):
    """ttk: цвета нет, фон поверхности — стиль по bg (theme.ttk_style). Значок и подсказка — при построении,
    вид кнопки со значком (button_look) — по тексту в refresh."""

    def create(self, r: Renderer, master) -> tk.Widget:
        cfg = self.section.config
        return button(master, "", lambda: r._on_callback(self.section.callback), icon=cfg.get("icon", ""),
                      hint=cfg.get("hint", ""))

    def props(self, style: dict[str, object], data: object) -> dict[str, object]:
        text = str(resolve(self.section.value[0], data)) if self.section.value else ""
        look = button_look(text) if self.section.config.get("icon") else {}
        return {"text": text, "style": button_style(style["bg"], style.get("kind", "")), **look}


_NODES = {View: _ColNode, Col: _ColNode, Row: _RowNode, Text: _TextNode, Button: _ButtonNode}


def _node_type(section) -> type[_Node]:
    """Узел базового элемента: у подклассов (parts.py) — ближайшего по MRO."""
    return next(_NODES[c] for c in type(section).__mro__ if c in _NODES)


class Renderer:
    """on_callback(callback) вызывается при нажатии секции с этим callback."""

    def __init__(self, on_callback: Callable[[object], None]) -> None:
        self._on_callback = on_callback

    def build(self, section, master) -> _Node:
        """Узел секции и её поддерева на виджете master. Раскладка (size, gap, p, m, align, self) — при построении,
        цвета и шрифт — в refresh."""
        node = _node_type(section)(self, section, master)
        node.children = [self.build(child, node.widget) for child in section.children]
        if node.children:
            node.place(node.children)
        return node
