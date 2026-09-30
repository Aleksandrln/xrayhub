"""Цвета, шрифты, масштаб, стили ttk (тема sv-ttk) и форматирование для GUI."""
from __future__ import annotations

import colorsys
import functools
import re
import sys
import tkinter as tk
from tkinter import font as tkfont, ttk

import sv_ttk

# Тёплые нейтральные тона. Спрайты sv-ttk перекрашиваются под них в _tint.
BG = "#1f1f1d"
PANEL = "#262624"
CARD = "#30302e"
ROW_HOVER = "#353532"
ROW_ACTIVE = "#183044"  # выбранная строка: оттенок ACCENT, отличается от ROW_HOVER
BADGE = "#40403e"
BORDER = "#3d3d3a"
_SELECT = "#2a5aa8"  # выделенный текст
# Контраст текста на CARD, ROW_HOVER и ROW_ACTIVE не ниже 4.5:1 (WCAG AA): у MUTED ~6.7, у GREY ~4.7, у RED ~5.
TEXT = "#faf9f5"
MUTED = "#c2c0b6"
ACCENT = "#57c8ff"
GREEN = "#5cc98a"
YELLOW = "#e8b95a"
RED = "#ff7f76"
GREY = "#a3a198"

# Segoe UI Variable (Windows 11) рисуется на мелких кеглях ровнее, чем Segoe UI. Выбирается в setup.
_FAMILIES = ("Segoe UI Variable Text", "Segoe UI") if sys.platform == "win32" else ("DejaVu Sans",)
_FAMILY = _FAMILIES[-1]
_scale = 1.0
_SV = "ttk::theme::sv_dark"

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
    global _scale, _FAMILY
    _scale = root.winfo_fpixels("1i") / 96
    _FAMILY = next((f for f in _FAMILIES if f in tkfont.families(root)), _FAMILIES[-1])
    sv_ttk.set_theme("dark", root)
    _tint(root)
    for key, value in (("-bg", BG), ("-fg", TEXT), ("-disfg", GREY), ("-selbg", _SELECT), ("-selfg", TEXT)):
        root.tk.call("set", f"{_SV}::colors({key})", value)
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
    for base in ("TEntry", "TCombobox"):  # у sv-ttk неактивный текст #757575 — контраст ~3
        style.map(base, foreground=[("disabled", GREY)])
    for base in ("TButton", "Accent.TButton", "Toolbutton"):
        style.configure(base, padding=px(14, 5, 14, 6))
    style.configure("Toolbutton", foreground=TEXT)
    # sv-ttk задаёт высоту строки без учёта DPI, а выделенную строку — почти цветом фона.
    style.configure("Treeview", rowheight=px(26))
    style.map("Treeview", background=[("selected", ROW_ACTIVE)])
    for bg, surface in _SURFACES.items():
        for base in _STYLED:
            style.configure(f"{surface}.{base}", background=bg)


def _rgb(color: str) -> tuple[float, ...]:
    return tuple(int(color[i:i + 2], 16) / 255 for i in (1, 3, 5))


def _tint(root: tk.Tk) -> None:
    """Картинки sv-ttk (кнопки, поля, переключатели) — в палитру: серые теплее, синий акцент → ACCENT."""
    to_h, to_l, to_s = colorsys.rgb_to_hls(*_rgb(ACCENT))
    _, from_l, from_s = colorsys.rgb_to_hls(*_rgb(root.tk.call("set", f"{_SV}::colors(-accent)")))

    @functools.cache
    def convert(color: str) -> str:  # "#rrggbbaa"
        h, light, s = colorsys.rgb_to_hls(*_rgb(color))
        if s > .15 and .5 < h < .62:
            rgb = colorsys.hls_to_rgb(to_h, min(1, light * to_l / from_l), min(1, s * to_s / from_s))
        else:
            rgb = tuple(v + d / 255 for v, d in zip(_rgb(color), (3, 3, 1)))
        return "#" + "".join(f"{round(min(1, v) * 255):02x}" for v in rgb) + color[7:]

    for name in root.tk.splitlist(root.tk.call("array", "names", f"{_SV}::I")):
        image = root.tk.call("set", f"{_SV}::I({name})")
        rows = root.tk.call(image, "data", "-format", ("default", "-colorformat", "rgba"))
        data = [[convert(c) for c in root.tk.splitlist(row)] for row in root.tk.splitlist(rows)]
        root.tk.call(image, "put", data)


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
