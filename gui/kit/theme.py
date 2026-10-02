"""Тона цветов и форматирование для GUI. Сами цвета — в ui/theme.slint (Theme.tone)."""
from __future__ import annotations

import re

# Тона: имя цвета, которое разметка переводит в цвет (Theme.tone). В строках моделей — строкой, чтобы
# сравнение строк при обновлении (ui.Rows) не зависело от объектов цвета.
TEXT = "text"
MUTED = "muted"
ACCENT = "accent"
GREEN = "green"
YELLOW = "yellow"
RED = "red"
GREY = "grey"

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


def plural(n: int, one: str, few: str, many: str) -> str:
    """Форма по числу: 1 участник, 2 участника, 5 участников; шаблон получает {n}."""
    form = one if n % 10 == 1 and n % 100 != 11 else few if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else many
    return form.format(n=n)


def ping_text(ms: int | None | bool) -> tuple[str, str]:
    """(текст, тон). -1 — идёт проверка, None — недоступен, отсутствие ключа — не проверялся."""
    if ms is False:
        return "", MUTED
    if ms == -1:
        return "…", MUTED
    if ms is None:
        return "n/a", RED
    return f"{ms} мс", GREEN if ms < 300 else YELLOW if ms < 800 else RED
