"""Флаги стран для строк списков: assets/flags.zip — SVG 4:3 из flag-icons (MIT, лицензия внутри архива).
SVG рисует сам Tk 9, поэтому размер точный при любом DPI."""
from __future__ import annotations

import tkinter as tk
import zipfile
from pathlib import Path

from .widgets import px

_ZIP = Path(__file__).resolve().parents[2] / "assets" / "flags.zip"
_cache: dict[str, tk.PhotoImage] = {}


def flag(code: str) -> tk.PhotoImage:
    """Флаг по коду страны (BR); нет флага — прозрачная картинка того же размера, чтобы текст строк не съезжал."""
    if code not in _cache:
        h = px(18)
        img = tk.PhotoImage(width=h * 4 // 3 + px(8), height=h)  # справа прозрачный отступ до текста строки
        try:
            with zipfile.ZipFile(_ZIP) as z:
                img.copy_replace(tk.PhotoImage(data=z.read(f"{code.lower()}.svg"), format=f"svg -scaletoheight {h}"))
        except (KeyError, OSError, tk.TclError):
            pass
        _cache[code] = img
    return _cache[code]
