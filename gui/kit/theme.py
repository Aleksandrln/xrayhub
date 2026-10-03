"""Тона цветов и форматирование для GUI. Сами цвета — в ui/theme.slint (Theme.tone)."""
from __future__ import annotations

import re
import zlib

# Тона: имя цвета, которое разметка переводит в цвет (Theme.tone). В строках моделей — строкой, чтобы
# сравнение строк при обновлении (ui.Rows) не зависело от объектов цвета.
MUTED = "muted"
ACCENT = "accent"
GREEN = "green"
YELLOW = "yellow"
RED = "red"
GREY = "grey"
_APP_HUES = 8  # цветов значков приложений: Theme.app

_FLAG = re.compile("([\U0001F1E6-\U0001F1FF])([\U0001F1E6-\U0001F1FF])")
_ASTRAL = re.compile("[\U00010000-\U0010FFFF️‍]")


def split_flag(name: str) -> tuple[str, str]:
    """'🇧🇷 Brazil 🚀' → ('BR', 'Brazil'). Цветные эмодзи шрифт может не нарисовать, поэтому флаг становится
    кодом страны для картинки (flags.flag), остальные эмодзи убираются."""
    cc = ""
    if m := _FLAG.search(name):
        cc = "".join(chr(ord(c) - 0x1F1E6 + ord("A")) for c in m.groups())
        name = name[:m.start()] + name[m.end():]
    name = " ".join(_ASTRAL.sub("", name).split())
    return cc, name


def app_hue(name: str) -> int:
    """Цвет значка приложения (Theme.app): один и тот же для имени между запусками, поэтому не hash()."""
    return zlib.crc32(name.lower().encode()) % _APP_HUES


def plain(text: str) -> str:
    """Все флаги → коды стран, прочие символы вне BMP убираются (для сообщений с именами серверов)."""
    text = _FLAG.sub(lambda m: "".join(chr(ord(c) - 0x1F1E6 + ord("A")) for c in m.groups()), text)
    return _ASTRAL.sub("", text)


def fmt_speed(bps: float) -> str:
    return fmt_bytes(bps) + "/с"


def fmt_traffic(up: float, down: float) -> str:
    """«↑ 0.9  ↓ 6.1 МБ/с»: единица одна на оба числа — по большему."""
    scale, unit = 1, "Б"
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if max(up, down) < 1024 * scale or unit == "ГБ":
            break
        scale *= 1024
    digits = 0 if unit == "Б" else 1
    return f"↑ {up / scale:.{digits}f}  ↓ {down / scale:.{digits}f} {unit}/с"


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
    """(текст, тон). -1 — идёт проверка, None — недоступен, отсутствие ключа — не проверялся."""
    if ms is False:
        return "", MUTED
    if ms == -1:
        return "…", MUTED
    if ms is None:
        return "n/a", RED
    return f"{ms} мс", GREEN if ms < 300 else YELLOW if ms < 800 else RED
