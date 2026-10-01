"""Круглая кнопка питания: SVG (круг со свечением и значок), картинка меняется только при смене вида."""
from __future__ import annotations

import tkinter as tk

from .icons import shape, svg_image
from .widgets import tip
from .theme import BG, MUTED, ROW_HOVER, px


def _face(color: str, active: bool, hover: bool) -> str:
    """viewBox 48: свечение (active), круг с обводкой, значок."""
    glow = (f'<radialGradient id="g"><stop offset=".7" stop-color="{color}" stop-opacity=".35"/>'
            f'<stop offset="1" stop-color="{color}" stop-opacity="0"/></radialGradient>'
            f'<circle cx="24" cy="24" r="24" fill="url(#g)"/>') if active else ""
    return (glow + f'<circle cx="24" cy="24" r="19" fill="{ROW_HOVER if hover else BG}" stroke="{color}" '
            f'stroke-opacity="{".9" if active else ".5"}" stroke-width="2"/>'
            f'<g transform="translate(14 14) scale(.84)">{shape("power", color)}</g>')


class PowerButton(tk.Canvas):
    """size — диаметр в пикселях макета."""

    def __init__(self, master, size: int, command, hint: str = "") -> None:
        super().__init__(master, width=px(size), height=px(size), bg=master.cget("bg"), highlightthickness=0,
                         cursor="hand2")
        self._size, self._command = size, command
        self._look = (MUTED, False)
        self._hover = False
        self._painted: tuple = ()
        self._face = self.create_image(px(size) / 2, px(size) / 2)
        if hint:
            tip(self, hint)
        self.bind("<Button-1>", self.on_click)
        self.bind("<Enter>", self.on_enter, add="+")
        self.bind("<Leave>", self.on_leave, add="+")
        self._paint()

    def show(self, color: str, active: bool) -> None:
        """active — свечение и яркая обводка."""
        self._look = (color, active)
        self._paint()

    def _paint(self) -> None:
        """Подложка — только при смене вида: новая картинка Canvas перерисовывается целиком."""
        if (look := (*self._look, self._hover)) == self._painted:
            return
        self._painted = look
        self.itemconfigure(self._face, image=svg_image(_face(*look), 48, self._size))

    # --- обработчики ---

    def on_click(self, _e=None) -> None:
        self._command()

    def on_enter(self, _e=None) -> None:
        self._hover = True
        self._paint()

    def on_leave(self, _e=None) -> None:
        self._hover = False
        self._paint()
