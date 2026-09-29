"""Цвета, шрифты и форматирование для GUI."""
from __future__ import annotations

import re
import sys

BG = "#16171d"
PANEL = "#1d1e25"
CARD = "#23242c"
ROW_HOVER = "#2b2c35"
ROW_ACTIVE = "#31323d"
BADGE = "#34353f"
BORDER = "#2e2f39"
TEXT = "#e8e8ee"
MUTED = "#8b8c99"
ACCENT = "#7b68ee"
ACCENT_HOVER = "#6a58dd"
GREEN = "#3ec07d"
YELLOW = "#e0b341"
RED = "#e5534b"
GREY = "#5d5e6a"

_FAMILY = "Segoe UI" if sys.platform == "win32" else "DejaVu Sans"


def font(size: int = 10, weight: str = "normal") -> tuple:
    return (_FAMILY, size, weight)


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
