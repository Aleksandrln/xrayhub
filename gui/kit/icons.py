"""Значки: контуры 24×24 в SVG, их рисует сам Tk 9. Размер точный при любом DPI и одинаковый у всех значков,
в отличие от символов шрифта (☰ ⚙ ⚡ берутся из разных шрифтов и получаются разного размера)."""
from __future__ import annotations

import tkinter as tk

from .theme import TEXT, px

_PATHS = {
    "subs": '<path d="M4 6h16M4 12h16M4 18h16"/>',
    "rules": '<path d="M4 7h16M16 3l4 4-4 4M20 17H4M8 13l-4 4 4 4"/>',
    "conns": '<path d="M8 20V4M4 8l4-4 4 4M16 4v16M12 16l4 4 4-4"/>',
    "log": '<rect x="5" y="3" width="14" height="18" rx="2"/><path d="M9 8h6M9 12h6M9 16h3"/>',
    "settings": '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>',
    "ping": '<path d="M13 2 4 14h7l-1 8 9-12h-7z"/>',
    "refresh": '<path d="M20 12a8 8 0 1 1-2.4-5.7M20 3v5h-5"/>',
    "more": '<g fill="{color}"><circle cx="5" cy="12" r="1.5"/><circle cx="12" cy="12" r="1.5"/>'
            '<circle cx="19" cy="12" r="1.5"/></g>',
    "up": '<path d="M12 19V5M6 11l6-6 6 6"/>',
    "down": '<path d="M12 5v14M6 13l6 6 6-6"/>',
    "power": '<path d="M12 3v8M7.5 6.3a8 8 0 1 0 9 0"/>',
    "server": '<rect x="4" y="4" width="16" height="7" rx="1.5"/><rect x="4" y="13" width="16" height="7" rx="1.5"/>'
              '<path d="M8 7.5h.01M8 16.5h.01"/>',
    "copy": '<rect x="9" y="9" width="12" height="12" rx="2"/>'
            '<path d="M5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1"/>',
    "play": '<path d="M7 4.5v15l12-7.5z" fill="{color}"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "check": '<path d="M5 12.5l4.5 4.5L19 7"/>',
    "caret": '<path d="M7 10l5 5 5-5"/>',
}
_cache: dict[tuple, tk.PhotoImage] = {}


def shape(name: str, color: str) -> str:
    """Контур значка для вставки в другой SVG (координаты 0–24)."""
    return (f'<g fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
            + _PATHS[name].format(color=color) + "</g>")


def svg_image(body: str, box: int, size: int) -> tk.PhotoImage:
    """SVG с viewBox 0 0 box box → картинка size×size пикселей экрана (size — в пикселях макета)."""
    key = (body, box, size)
    if key not in _cache:
        data = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{box}" height="{box}" viewBox="0 0 {box} {box}">'
                f'{body}</svg>')
        _cache[key] = tk.PhotoImage(data=data, format=f"svg -scaletoheight {px(size)}")
    return _cache[key]


def icon(name: str, size: int = 16, color: str = TEXT) -> tk.PhotoImage:
    return svg_image(shape(name, color), 24, size)
