"""Круглая кнопка питания: подложка — SVG (кольца, свечение, значок), подписи — текст Canvas."""
from __future__ import annotations

import tkinter as tk

from .cache import Cache, CanvasItem
from .icons import shape, svg_image
from .widgets import tip
from .theme import BG, CARD, MUTED, ROW_HOVER, TEXT, font, px


def _glow(gid: str, color: str, cx: float, cy: float, r: float, inner: float) -> str:
    return (f'<radialGradient id="{gid}"><stop offset="{inner}" stop-color="{color}" stop-opacity=".25"/>'
            f'<stop offset="1" stop-color="{color}" stop-opacity="0"/></radialGradient>'
            f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="url(#{gid})"/>')


def _face(color: str, active: bool, hover: bool, big: bool) -> str:
    """Большая (viewBox 200): свечение, внешнее кольцо, широкое кольцо, круг со значком над подписями.
    Малая (viewBox 40): круг со значком."""
    edge = f'stroke="{color}" stroke-opacity="{".9" if active else ".5"}" stroke-width="2"'
    if not big:
        return (f'<circle cx="20" cy="20" r="18" fill="{ROW_HOVER if hover else BG}" {edge}/>'
                f'<g transform="translate(10 10) scale(.84)">{shape("power", color)}</g>')
    return ((_glow("g", color, 100, 100, 100, .8) if active else "")
            + f'<circle cx="100" cy="100" r="97" fill="none" stroke="{color}" stroke-opacity=".35"/>'
            + f'<circle cx="100" cy="100" r="91" fill="{ROW_HOVER if hover else CARD}"/>'
            + f'<circle cx="100" cy="100" r="76" fill="{BG}" {edge}/>'
            + (_glow("i", color, 100, 70, 30, 0) if active else "")
            + f'<g transform="translate(82 50) scale(1.5)">{shape("power", color)}</g>')


class PowerButton(tk.Canvas):
    """size — диаметр в пикселях макета. Большая кнопка (big) показывает под значком состояние и таймер."""

    def __init__(self, master, size: int, command, big: bool = False, hint: str = "") -> None:
        super().__init__(master, width=px(size), height=px(size), bg=master.cget("bg"), highlightthickness=0,
                         cursor="hand2")
        self._size, self._command, self._big = size, command, big
        self._look = (MUTED, False)
        self._hover = False
        self._painted: tuple = ()
        self._texts = Cache()
        c = px(size) / 2
        self._face = self.create_image(c, c)
        if big:
            self._caption = self.create_text(c, c + px(size * .12), font=font(9, "bold"), fill=TEXT)
            self._timer = self.create_text(c, c + px(size * .24), font=font(10, "bold"))
        if hint:
            tip(self, hint)
        self.bind("<Button-1>", self.on_click)
        self.bind("<Enter>", self.on_enter, add="+")
        self.bind("<Leave>", self.on_leave, add="+")
        self._paint()

    def show(self, color: str, active: bool, caption: str = "", timer: str = "") -> None:
        """active — свечение и яркая обводка."""
        self._look = (color, active)
        if self._big:
            self._texts.set(CanvasItem(self, self._caption), text=caption)
            self._texts.set(CanvasItem(self, self._timer), text=timer, fill=color)
        self._paint()

    def _paint(self) -> None:
        """Подложка — только при смене вида: новая картинка Canvas перерисовывается целиком."""
        if (look := (*self._look, self._hover)) == self._painted:
            return
        self._painted = look
        body = _face(*look, self._big)
        self.itemconfigure(self._face, image=svg_image(body, 200 if self._big else 40, self._size))

    # --- обработчики ---

    def on_click(self, _e=None) -> None:
        self._command()

    def on_enter(self, _e=None) -> None:
        self._hover = True
        self._paint()

    def on_leave(self, _e=None) -> None:
        self._hover = False
        self._paint()
