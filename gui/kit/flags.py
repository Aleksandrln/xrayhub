"""Флаги стран: assets/flags.zip — SVG 4:3 из flag-icons (MIT, лицензия внутри архива).
SVG рисует сам Tk 9, поэтому размер точный при любом DPI."""
from __future__ import annotations

import tkinter as tk
import zipfile
from pathlib import Path

from .theme import px

_ZIP = Path(__file__).resolve().parents[2] / "assets" / "flags.zip"
_flags: dict[str, tk.PhotoImage] = {}  # код страны → флаг; "" — прозрачная заглушка


def _load() -> None:
    """Все флаги архива за один раз, каждый в картинке одного размера."""
    h = px(18)
    _flags[""] = tk.PhotoImage(width=h * 4 // 3, height=h)
    try:
        with zipfile.ZipFile(_ZIP) as z:
            for name in z.namelist():
                if not name.endswith(".svg"):
                    continue
                img = tk.PhotoImage(width=h * 4 // 3, height=h)
                try:
                    img.copy_replace(tk.PhotoImage(data=z.read(name), format=f"svg -scaletoheight {h}"))
                except tk.TclError:
                    continue
                _flags[name.removesuffix(".svg").upper()] = img
    except OSError:
        pass


def flag(code: str) -> tk.PhotoImage:
    """Флаг по коду страны (BR); нет флага — прозрачная картинка того же размера, чтобы текст строк не съезжал."""
    if not _flags:
        _load()
    return _flags.get(code, _flags[""])
