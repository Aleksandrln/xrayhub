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
    """Пункт меню. action — функция или список пунктов (вложенный список рядом с пунктом, одного уровня);
    search — поле поиска во вложенном списке: по введённому тексту даёт его пункты; panel — функция открывает
    панель серверов рядом с меню, у пункта стрелка, как у вложенного. Меню остаётся открытым. icon — значок из
    ui/icons, hint — серый текст справа, danger — красный пункт, mono — моноширинный текст. Строка группы или
    сервера: flag — код страны (флаг вместо значка), dot — тон точки состояния, detail — вторая строка (пункт
    выше), right — текст справа тоном right_tone (пинг)."""
    text: str
    action: Callable[[], None] | list
    icon: str = ""
    hint: str = ""
    checked: bool = False
    panel: bool = False
    danger: bool = False
    mono: bool = False
    flag: str = ""
    dot: str = ""
    detail: str = ""
    right: str = ""
    right_tone: str = ""
    search: Callable[[str], list] | None = None


@dataclass(frozen=True)
class Label:
    """Заголовок раздела меню: мелкий серый текст."""
    text: str


@dataclass(frozen=True)
class MenuHead:
    """Шапка меню вместо заголовка: имя, плашка состояния (текст и тон), строка под ними."""
    name: str
    status: str
    tone: str
    detail: str


# Пункт меню: Item, (текст, действие) или (текст, действие, отмечен); (текст,) — пояснение мелким текстом;
# Label — заголовок раздела; "-" — разделитель; ложное значение пропускается.
type MenuItem = Item | Label | tuple | str | None | bool
