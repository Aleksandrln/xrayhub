"""Пункты меню окна (MainWindow.menu) и значки для них."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import slint

_ICONS = Path(__file__).resolve().parents[1] / "ui" / "icons"
_icons: dict[str, slint.Image] = {}  # одна картинка на значок


def icon(name: str) -> slint.Image:
    """Значок из ui/icons; "" — пустая картинка (у пункта без значка)."""
    if name not in _icons:
        _icons[name] = slint.Image.load_from_path(_ICONS / f"{name}.svg") if name else \
            slint.Image.load_from_svg_data(b'<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>')
    return _icons[name]


@dataclass(frozen=True)
class Item:
    """Пункт меню. action — функция или список пунктов (вложенное меню); panel — функция открывает панель
    серверов рядом с меню (меню остаётся), у пункта стрелка, как у вложенного. icon — значок из ui/icons, hint —
    серый текст справа, danger — красный пункт, mono — моноширинный текст."""
    text: str
    action: Callable[[], None] | list
    icon: str = ""
    hint: str = ""
    checked: bool = False
    panel: bool = False
    danger: bool = False
    mono: bool = False


@dataclass(frozen=True)
class MenuHead:
    """Шапка меню вместо заголовка: имя, плашка состояния (текст и тон), строка под ними."""
    name: str
    status: str
    tone: str
    detail: str


# Пункт меню: Item, (текст, действие) или (текст, действие, отмечен); (текст,) — пояснение мелким текстом;
# "-" — разделитель; ложное значение пропускается.
type MenuItem = Item | tuple | str | None | bool
