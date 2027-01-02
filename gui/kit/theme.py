"""Тона цветов и форматирование для GUI. Сами цвета — в ui/kit/theme.slint (Theme.tone)."""
from __future__ import annotations

import functools
import re
import zlib

from common.texts import T

# Тона: имя цвета, которое разметка переводит в цвет (Theme.tone). В строках моделей — строкой, чтобы
# сравнение строк при обновлении (ui.Rows) не зависело от объектов цвета.
TEXT = "text"
MUTED = "muted"
ACCENT = "accent"
GREEN = "green"
YELLOW = "yellow"
RED = "red"
GREY = "grey"
_APP_HUES = 8  # цветов значков приложений: Theme.app

_FLAG = re.compile("([\U0001F1E6-\U0001F1FF])([\U0001F1E6-\U0001F1FF])")
_ASTRAL = re.compile("[\U00010000-\U0010FFFF️‍]")


def _country(flag: re.Match[str]) -> str:
    """Код страны флага-эмодзи (_FLAG): 🇧🇷 → BR."""
    return "".join(chr(ord(c) - 0x1F1E6 + ord("A")) for c in flag.groups())


@functools.lru_cache(8192)
def split_flag(name: str) -> tuple[str, str]:
    """'🇧🇷 Brazil 🚀' → ('BR', 'Brazil'). Цветные эмодзи шрифт может не нарисовать, поэтому флаг становится
    кодом страны для картинки (flags.flag), остальные эмодзи убираются. С кэшем: списки серверов перерисовываются
    целиком."""
    cc = ""
    if m := _FLAG.search(name):
        cc = _country(m)
        name = name[:m.start()] + name[m.end():]
    name = " ".join(_ASTRAL.sub("", name).split())
    return cc, name


def app_hue(name: str) -> int:
    """Цвет значка приложения (Theme.app): один и тот же для имени между запусками, поэтому не hash()."""
    return zlib.crc32(name.lower().encode()) % _APP_HUES


def plain(text: str) -> str:
    """Все флаги → коды стран, прочие символы вне BMP убираются (для сообщений с именами серверов)."""
    return _ASTRAL.sub("", _FLAG.sub(_country, text))


def plain_name(name: str) -> str:
    """Имя сервера без флага и эмодзи; из одних эмодзи — с кодом страны вместо флага."""
    return plain(split_flag(name)[1] or name)


def _units() -> tuple[str, ...]:
    return T.units.bytes, T.units.kb, T.units.mb, T.units.gb


def fmt_bytes(n: float) -> str:
    units = _units()
    for unit in units:
        if n < 1024 or unit == units[-1]:
            return T.units.size.format(n=f"{n:.0f}" if unit == units[0] else f"{n:.1f}", unit=unit)
        n /= 1024
    return ""


def fmt_speed(bps: float) -> str:
    return T.units.speed.format(size=fmt_bytes(bps))


def fmt_pair(a: float, b: float) -> tuple[str, str, str]:
    """Два объёма в одной единице — по большему: ("0.9", "6.1", "МБ")."""
    scale, units = 1, _units()
    for unit in units:
        if max(a, b) < 1024 * scale or unit == units[-1]:
            break
        scale *= 1024
    digits = 0 if unit == units[0] else 1
    return f"{a / scale:.{digits}f}", f"{b / scale:.{digits}f}", unit


def fmt_traffic(up: float, down: float) -> str:
    """«↑ 0.9  ↓ 6.1 МБ/с»."""
    up_s, down_s, unit = fmt_pair(up, down)
    return T.units.traffic.format(up=up_s, down=down_s, unit=unit)


def fmt_clock(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600:02}:{sec % 3600 // 60:02}:{sec % 60:02}"


def fmt_uptime(sec: int) -> str:
    if sec < 60:
        return T.units.sec.format(n=sec)
    if sec < 3600:
        return T.units.min.format(n=sec // 60)
    return T.units.hours.format(h=sec // 3600, m=sec % 3600 // 60)


def ping_text(ms: int | None | bool) -> tuple[str, str]:
    """(текст, тон). -1 — идёт проверка, None — недоступен, отсутствие ключа — не проверялся."""
    if ms is False:
        return "", MUTED
    if ms == -1:
        return "…", MUTED
    if ms is None:
        return T.units.no_ping, RED
    return T.units.ms.format(n=ms), GREEN if ms < 300 else YELLOW if ms < 800 else RED
