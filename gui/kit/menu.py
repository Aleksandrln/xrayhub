"""Пункты списков (меню, панель серверов, диалоги) и ItemList — список пунктов в разметке (list.slint)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import slint

from .flags import flag
from .ui import Rows

_ICONS = Path(__file__).resolve().parents[1] / "ui" / "icons"
_icons: dict[str, slint.Image] = {}  # одна картинка на значок

# Высоты в list.slint: пункт, пункт со второй строкой, разделитель, пояснение, заголовок раздела, сворачиваемый
# раздел, поле поиска с отступом, плашка с отступом.
_ITEM_H, _TALL_H, _SEP_H, _NOTE_H, _LABEL_H, _FOLD_H, _SEARCH_H, _WARN_H = 30, 42, 9, 62, 24, 34, 38, 62
_UNDO = "undo:"  # префикс ключа кнопки «Вернуть» строки процесса: его добавляет ItemList в list.slint
_BLANK = {"kind": "item", "id": "", "text": "", "detail": "", "has_icon": False, "has_flag": False, "dot": "",
          "hint": "", "right": "", "right_tone": "", "checked": False, "submenu": False, "panel": False,
          "danger": False, "mono": False, "disabled": False, "folded": False, "warn": "", "keep": False, "dim": False,
          "letter": "", "hue": 0, "running": False, "undo": ""}


def _icon(name: str) -> slint.Image:
    """Значок из ui/icons; "" — пустая картинка (у пункта без значка)."""
    if name not in _icons:
        _icons[name] = slint.Image.load_from_path(_ICONS / f"{name}.svg") if name else \
            slint.Image.load_from_svg_data(b'<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>')
    return _icons[name]


@dataclass(frozen=True)
class Item:
    """Пункт. action — функция или список пунктов (в меню — вложенный список рядом с пунктом, одного уровня);
    search — поле поиска во вложенном списке: по введённому тексту даёт его пункты; panel — функция открывает
    следующий список (панель серверов рядом с меню или диалогом), у пункта стрелка, как у вложенного. icon —
    значок из ui/icons, hint — серый текст справа, checked — галочка и подсветка, danger — красный пункт, mono —
    моноширинный текст, disabled — серый, не нажимается, dim — приглушённый текст, warn — плашка под списком, пока
    пункт под курсором. keep — щелчок не закрывает меню (списки перестраиваются), page — action открывает другое
    меню на месте этого (стрелка, как у вложенного). Вложенный список: heading — заголовок над ним, placeholder —
    подсказка поля поиска. Строка группы или сервера: flag — код страны (флаг вместо значка), dot — тон точки
    состояния, detail — вторая строка, right — текст справа тоном right_tone (пинг)."""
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
    disabled: bool = False
    warn: str = ""
    dim: bool = False
    keep: bool = False
    page: bool = False
    heading: str = ""
    placeholder: str = ""


@dataclass(frozen=True)
class App:
    """Строка процесса: значок exe (image; None — буква letter на цветном квадрате, hue — Theme.app), running —
    зелёная точка на значке, checked — галочка, hint — серый текст справа, undo — кнопка «Вернуть» перед галочкой
    (undo_hint — её подсказка). Щелчок не закрывает меню (MenuLayer)."""
    text: str
    action: Callable[[], None]
    image: slint.Image | None
    letter: str
    hue: int
    running: bool
    checked: bool
    hint: str = ""
    undo: Callable[[], None] | None = None
    undo_hint: str = ""


@dataclass(frozen=True)
class Label:
    """Заголовок раздела: мелкий серый текст."""
    text: str


@dataclass(frozen=True)
class Fold:
    """Заголовок сворачиваемого раздела: стрелка, имя, справа count; action сворачивает или разворачивает."""
    text: str
    action: Callable[[], None]
    count: str
    folded: bool
    disabled: bool = False


@dataclass(frozen=True)
class MenuHead:
    """Шапка меню вместо заголовка: имя, плашка состояния (текст и тон), строка под ними; on_delete — корзина
    справа от плашки, delete_hint — её подсказка; on_rename — карандаш у имени, rename_hint — его подсказка."""
    name: str
    status: str
    tone: str
    detail: str
    on_delete: Callable[[], None] | None = None
    delete_hint: str = ""
    on_rename: Callable[[], None] | None = None
    rename_hint: str = ""


# Пункт: Item, App, Fold, (текст, действие) или (текст, действие, отмечен); (текст,) — пояснение мелким текстом;
# Label — заголовок раздела; "-" — разделитель; ложное значение пропускается.
type MenuItem = Item | App | Fold | Label | tuple | str | None | bool


class ItemList:
    """Список пунктов в разметке (ItemList в list.slint): у target свойства <prefix>items и, с поиском,
    <prefix>query. Колбэки <prefix>picked и <prefix>searched владелец привязывает к on_pick и on_search.
    Модель одна (Rows): при перестройке Slint получает только изменённые строки, прокрутка и наведение остаются."""

    def __init__(self, target: object, prefix: str) -> None:
        self._target, self._prefix = target, prefix
        self._items: list[MenuItem] | Callable[[str], list[MenuItem]] = []
        self._actions: dict[str, Item | App | Fold] = {}  # id строки → пункт
        self._rows = Rows()
        setattr(target, prefix + "items", self._rows)

    def show(self, items: list[MenuItem] | Callable[[str], list[MenuItem]]) -> int:
        """Пункты или функция «текст поиска → пункты» (текст сброшен). Высота списка; 0 — пунктов нет."""
        self._items = items
        if callable(items):
            setattr(self._target, self._prefix + "query", "")
        return self.refresh()

    def refresh(self) -> int:
        """Пункты заново по тексту поиска; высота списка."""
        items = self._items(getattr(self._target, self._prefix + "query")) if callable(self._items) else self._items
        rows, self._actions = _build_rows(items)
        self._rows.show(rows)
        if not rows:
            return 0
        return (sum(map(_height, rows)) + (_SEARCH_H if callable(self._items) else 0)
                + (_WARN_H if any(r["warn"] for r in rows) else 0))

    def item(self, key: str) -> Item | App | Fold | None:
        return self._actions.get(key)

    def on_pick(self, key: str) -> None:
        """Пункт с действием-функцией; список пунктов открывает владелец (MenuLayer)."""
        if (item := self._actions.get(key)) and callable(item.action):
            item.action()

    def on_search(self, _text: str) -> None:
        self.refresh()


def _build_rows(items: list[MenuItem]) -> tuple[list[dict], dict[str, Item | App | Fold]]:
    """Строки ListRow и пункты по id строки; разделители не повторяются и не стоят в конце."""
    actions: dict[str, Item | App | Fold] = {}
    rows: list[dict] = []
    blank = _BLANK | {"icon": _icon(""), "flag": flag("")}
    for item in items:
        if item == "-":
            if rows and rows[-1]["kind"] != "sep":
                rows.append(blank | {"kind": "sep"})
        elif item and isinstance(item, tuple) and len(item) == 1:
            rows.append(blank | {"kind": "note", "text": item[0]})
        elif isinstance(item, Label):
            rows.append(blank | {"kind": "label", "text": item.text})
        elif isinstance(item, App):
            actions[key := str(len(actions))] = item
            if item.undo:  # кнопка «Вернуть» сообщает о щелчке ключом строки с префиксом _UNDO
                actions[_UNDO + key] = Item("", item.undo, keep=True)
            rows.append(blank | {"kind": "app", "id": key, "text": item.text, "icon": item.image or _icon(""),
                                 "has_icon": item.image is not None, "letter": item.letter, "hue": item.hue,
                                 "running": item.running, "checked": item.checked, "hint": item.hint, "keep": True,
                                 "undo": item.undo_hint if item.undo else ""})
        elif isinstance(item, Fold):
            actions[key := str(len(actions))] = item
            rows.append(blank | {"kind": "fold", "id": key, "text": item.text, "right": item.count,
                                 "folded": item.folded, "disabled": item.disabled})
        elif item:
            if isinstance(item, tuple):
                text, action, *mark = item
                item = Item(text, action, checked=bool(mark and mark[0]))
            if isinstance(item.action, list) and not item.action:
                continue
            actions[key := str(len(actions))] = item
            rows.append(blank | {"id": key, "text": item.text, "detail": item.detail, "icon": _icon(item.icon),
                                 "has_icon": bool(item.icon), "flag": flag(item.flag), "has_flag": bool(item.flag),
                                 "dot": item.dot, "hint": item.hint, "right": item.right,
                                 "right_tone": item.right_tone, "checked": item.checked,
                                 "submenu": item.panel or item.page or isinstance(item.action, list),
                                 "panel": item.panel, "danger": item.danger, "mono": item.mono,
                                 "disabled": item.disabled, "warn": item.warn, "keep": item.keep, "dim": item.dim})
    while rows and rows[-1]["kind"] == "sep":
        rows.pop()
    return rows, actions


def _height(row: dict) -> int:
    kind = row["kind"]
    return {"sep": _SEP_H, "note": _NOTE_H, "label": _LABEL_H, "fold": _FOLD_H}.get(kind) or \
        (_TALL_H if row["detail"] else _ITEM_H)
