"""Цвета, шрифты, масштаб, стили ttk (тема sv-ttk) и форматирование для GUI."""
from __future__ import annotations

import re
import sys
import tkinter as tk
from tkinter import font as tkfont, ttk

import sv_ttk

# BG и ACCENT совпадают с фоном и акцентом тёмной темы sv-ttk.
BG = "#1c1c1c"
PANEL = "#232323"
CARD = "#2b2b2b"
ROW_HOVER = "#333333"
ROW_ACTIVE = "#153043"  # выбранная строка: оттенок ACCENT, отличается от ROW_HOVER
BADGE = "#3d3d3d"
BORDER = "#363636"
# Контраст текста на CARD и ROW_ACTIVE не ниже 4.5:1 (WCAG AA): у MUTED ~7.3, у GREY ~4.5.
TEXT = "#ffffff"
MUTED = "#bdbdbd"
ACCENT = "#57c8ff"
GREEN = "#4cd68a"
YELLOW = "#f2c14e"
RED = "#ff6b63"
GREY = "#949494"

_FAMILY = "Segoe UI" if sys.platform == "win32" else "DejaVu Sans"
_scale = 1.0

# ttk-виджет заливает свой прямоугольник фоном стиля. На поверхностях цвета, отличного от BG, нужен
# производный стиль с их фоном («Card.TButton» наследует раскладку и картинки «TButton»).
_SURFACES = {PANEL: "Panel", CARD: "Card", ROW_ACTIVE: "Active"}
_STYLED = ("TButton", "Accent.TButton", "Toolbutton", "Switch.TCheckbutton", "TEntry", "TCombobox",
           "Vertical.TScrollbar", "Horizontal.TScrollbar")


# Кегли: 9 — вторичный текст, 10 — основной, 11 — заголовки секций и карточек, 16 — заголовок страницы.
def font(size: int = 10, weight: str = "normal") -> tuple:
    return (_FAMILY, size, weight)


def px(*values: int) -> int | tuple[int, ...]:
    """Размеры макета (пиксели при 96 dpi) → пиксели экрана. Шрифты в пунктах Tk масштабирует сам."""
    out = tuple(round(v * _scale) for v in values)
    return out[0] if len(out) == 1 else out


def ttk_style(bg: str, base: str = "TButton") -> str:
    """Стиль ttk `base` для виджета на поверхности цвета bg."""
    return f"{_SURFACES[bg]}.{base}" if bg in _SURFACES else base


def setup(root: tk.Tk) -> None:
    """Тема sv-ttk, шрифты и стили поверхностей. Вызывать до создания виджетов."""
    global _scale
    _scale = root.winfo_fpixels("1i") / 96
    sv_ttk.set_theme("dark", root)
    # Палитру (выделение текста, курсор, шрифт ttk) sv-ttk применяет в обработчике <<ThemeChanged>>. Его шлёт
    # и каждый ttk::style configure, а tk_setPalette в Tk 9 перекрашивает все существующие виджеты, включая
    # явно заданные цвета. Поэтому палитра применяется один раз, пока виджетов нет, и обработчик снимается.
    root.tk.call("configure_colors")
    root.bind_class(root.winfo_class(), "<<ThemeChanged>>", "")
    for name, size, weight in (("SunValleyCaptionFont", 9, "normal"), ("SunValleyBodyFont", 10, "normal"),
                               ("SunValleyBodyStrongFont", 10, "bold")):
        tkfont.nametofont(name, root).configure(family=_FAMILY, size=size, weight=weight)
    style = ttk.Style(root)
    # Отступы sv-ttk заданы в пикселях без учёта DPI.
    style.configure("TEntry", placeholderforeground=MUTED, padding=px(8, 4, 6, 5))
    style.configure("TCombobox", padding=px(8, 4, 0, 5))
    for base in ("TButton", "Accent.TButton", "Toolbutton"):
        style.configure(base, padding=px(14, 5, 14, 6))
    style.configure("Toolbutton", foreground=TEXT)
    # sv-ttk задаёт высоту строки без учёта DPI, а выделенную строку — почти цветом фона.
    style.configure("Treeview", rowheight=px(26))
    style.map("Treeview", background=[("selected", ROW_ACTIVE)])
    for bg, surface in _SURFACES.items():
        for base in _STYLED:
            style.configure(f"{surface}.{base}", background=bg)


_FLAG = re.compile("([\U0001F1E6-\U0001F1FF])([\U0001F1E6-\U0001F1FF])")
_ASTRAL = re.compile("[\U00010000-\U0010FFFF️‍]")


def split_flag(name: str) -> tuple[str, str]:
    """'🇧🇷 Brazil 🚀' → ('BR', 'Brazil'). Tk на Windows не рисует цветные эмодзи и символы
    вне BMP, поэтому флаг превращается в код страны, остальные эмодзи убираются."""
    cc = ""
    if m := _FLAG.search(name):
        cc = "".join(chr(ord(c) - 0x1F1E6 + ord("A")) for c in m.groups())
        name = name[:m.start()] + name[m.end():]
    name = " ".join(_ASTRAL.sub("", name).split())
    return cc, name


def plain(text: str) -> str:
    """Все флаги → коды стран, прочие символы вне BMP убираются (для сообщений с именами серверов)."""
    text = _FLAG.sub(lambda m: "".join(chr(ord(c) - 0x1F1E6 + ord("A")) for c in m.groups()), text)
    return _ASTRAL.sub("", text)


def fmt_speed(bps: float) -> str:
    return fmt_bytes(bps) + "/с"


def fmt_bytes(n: float) -> str:
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024 or unit == "ГБ":
            return f"{n:.0f} {unit}" if unit == "Б" else f"{n:.1f} {unit}"
        n /= 1024
    return ""


def fmt_clock(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600:02}:{sec % 3600 // 60:02}:{sec % 60:02}"


def fmt_uptime(sec: int) -> str:
    if sec < 60:
        return f"{sec} с"
    if sec < 3600:
        return f"{sec // 60} мин"
    return f"{sec // 3600} ч {sec % 3600 // 60} мин"


def ping_text(ms: int | None | bool) -> tuple[str, str]:
    """(текст, цвет). -1 — идёт проверка, None — недоступен, отсутствие ключа — не проверялся."""
    if ms is False:
        return "", MUTED
    if ms == -1:
        return "…", MUTED
    if ms is None:
        return "n/a", RED
    return f"{ms} мс", GREEN if ms < 300 else YELLOW if ms < 800 else RED
