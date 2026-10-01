"""Элементы макета gui/layout/: окно — дерево секций на уровне модуля. Секция только хранит аргументы,
виджеты не строит. Формат — gui/layout/README.md."""
from __future__ import annotations

import copy
import re
from collections.abc import Callable
from typing import Self

from magic_filter import MagicFilter


class _Element:
    """`Секция(значение, getter=, ui=, state=, when=, disabled=, callback=, subscribe=, style=, параметры…)[дети…]`.
    Параметры — _options класса, другой ключ — TypeError."""
    _options: frozenset[str] = frozenset()

    def __init__(self, *value: object, getter: object = None, ui: type | Callable | None = None,
                 state: State | type[StatesGroup] | None = None, when: object = None, disabled: object = None,
                 callback: object = None, subscribe: list[type] | None = None, style: object = None,
                 **config: object) -> None:
        if unknown := config.keys() - self._options:
            raise TypeError(f"{type(self).__name__}: нет параметров {sorted(unknown)}")
        self.value, self.getter, self._ui, self._state = value, getter, ui, state
        self._when, self._disabled = when, disabled
        self.callback, self._subscribe = callback, tuple(subscribe or ())
        self.config, self.style, self.children = config, style or {}, ()

    def __getitem__(self, children: _Element | tuple[_Element, ...]) -> Self:
        """Копия секции с этими детьми: `Row(style=s.line)[Text(…), Button(…)]`."""
        out = copy.copy(self)
        out.children = children if isinstance(children, tuple) else (children,)
        return out


def _subscriber_method(owner: type, key: str) -> str:
    """Метод владельца, подписанного на группу или класс событий: `SubForm.new` → `on_sub_form_new`."""
    return "on_" + re.sub(r"(?<!^)(?=[A-Z])", "_", owner.__name__).lower() + "_" + key


# --- значения ---

# Данные getter владельца, magic_filter: `D.status`, `~D.enabled`, `D.sub_id == MANUAL`,
# `D.url.startswith("https")`, `(D.shown == 0) & D.query`.
D = MagicFilter()

# Состояние экрана — экземпляр ui ближайшего корня: `U.query`. Поле ввода с U.x пишет в него, владелец меняет
# через self.ui; после изменения getter-ы вызываются заново.
U = MagicFilter()


class Fmt:
    """Шаблон с подстановкой: `Fmt("{shown} из {total}")` — данными секции, `Fmt("Порт {p}", p=D.port)` —
    указанными."""

    def __init__(self, template: str, **values: object) -> None:
        self.template, self.values = template, values


class If:
    """Значение по условию: `If(D.enabled, "Выключить", "Включить")`. Условие — как в when;
    допустимо везде, где значение: текст, style, параметр, callback."""

    def __init__(self, cond: object, then: object, otherwise: object = None) -> None:
        self._cond, self._then, self._otherwise = cond, then, otherwise


class Call:
    """Метод владельца с аргументами по данным: `Call(Owner.on_copy, D.socks)`. Без аргументов — сам метод:
    `callback=Owner.on_toggle`, `getter=Owner.get_ports`."""

    def __init__(self, method: Callable, *args: object) -> None:
        self.method, self.args = method, args


class State:
    """Состояние макета, атрибут StatesGroup: `Nav.log`. В state — секция показана, пока оно активно; в callback —
    переключить на него; в when/disabled — истинно, пока активно. Результат диалога в нём получает подписчик
    группы (`subscribe=[SubForm]` → `on_sub_form_new`)."""

    def __set_name__(self, owner: type, name: str) -> None:
        self._owner, self._key, self._method = owner, name, _subscriber_method(owner, name)


class StatesGroup:
    """Группа State: активно одно или ни одного. Активное хранит окно, одно на всё его дерево и диалоги;
    владелец читает `current(Nav)`, переключает `switch_to(Nav.log)`."""


class Event:
    """Событие макета, атрибут класса событий: действие, которое обрабатывает не владелец секции. Владелец
    подписывается на класс (`subscribe=[Port]`). `Port.remove` — с текущим элементом Each, `App.copy(D.socks)` —
    с перечисленными."""

    def __init__(self, args: tuple = (), origin: Event | None = None) -> None:
        self._args, self._origin = args, origin or self

    def __set_name__(self, owner: type, name: str) -> None:
        self._owner, self._key, self._method = owner, name, _subscriber_method(owner, name)

    def __call__(self, *args: object) -> Event:
        return Event(args, self._origin)


# --- стиль ---

class Font:
    """Шрифт: размер в пунктах, bold."""

    def __init__(self, size: int | None = None, bold: bool = False) -> None:
        self.size, self.bold = size, bold


class Pad:
    """Отступ в пикселях: x, y — число или (слева/сверху, справа/снизу)."""

    def __init__(self, x: int | tuple[int, int] = 0, y: int | tuple[int, int] = 0) -> None:
        self.x, self.y = x, y


# Остаток места по оси родителя, дополняется через |: `style=s.small | FILL`.
FILL = {"size": "fill"}


# --- корневые ---

class Window(_Element):
    """Главное окно, значение — заголовок; дети, owner и ui — как у View. size, minsize — (ширина, высота).
    start — метод владельца после показа окна, poll — каждые 100 мс, вернул True — перерисовка."""
    _options = frozenset({"owner", "size", "minsize", "start", "poll"})


class View(_Element):
    """Страница или панель, дети — как у Col; в окно встраивается через Include. owner — класс владельца,
    колбэки и getter — его методы. ui — dataclass или метод владельца `Owner.new_draft`, который его строит;
    экземпляр живёт с окном, Switch его не сбрасывает."""
    _options = frozenset({"owner"})


class Dialog(_Element):
    """Модальное окно, тело — форма; открыто, пока активно состояние его state (группы). ui — черновик на одно
    открытие: `Owner.new_draft` получает элемент, с которого диалог открыт. Escape — закрыть, Enter — callback
    (enter="none" — без него). owner — как у View, width — ширина."""
    _options = frozenset({"owner", "width", "enter"})


class Menu(_Element):
    """Меню у курсора: Item, Sep."""


class Tray(_Element):
    """Значок в трее и его меню: Item, Sep. owner — как у View, icon — файл в assets, tooltip — подсказка."""
    _options = frozenset({"owner", "icon", "tooltip"})


# --- контейнеры ---

class Col(_Element):
    """Дети сверху вниз в порядке записи."""


class Row(_Element):
    """Дети слева направо в порядке записи."""


class Card(_Element):
    """Col на фоне CARD."""


class Box(_Element):
    """Col в рамке с подписью на верхней линии (fieldset); значение — подпись, style outline — цвет линии
    и подписи."""


class Scroll(_Element):
    """Col с вертикальной прокруткой."""


class Each(_Element):
    """Значение — список из данных. Вложенные секции повторяются для каждого элемента и встают в родителя
    Each, как записанные в нём; сверка по полю key."""
    _options = frozenset({"key"})


class Switch(_Element):
    """state — группа: показывает вложенную секцию с активным состоянием группы, state у каждой — из неё.
    Пока в группе ничего не активно, активирует state первой."""


class Include(_Element):
    """Значение — View другого модуля макета со своим владельцем."""


class Header(_Element):
    """Значение — заголовок слева; вложенные кнопки — справа."""


class Tabs(_Element):
    """Навигация сверху вниз из Tab."""


class Tab(_Element):
    """Значение или дети — содержимое; callback — State, на который переключает клик, выделена, пока он активен."""


class Form(_Element):
    """Строки «подпись, виджет, подсказка»; style inline — подпись слева."""


class Field(_Element):
    """Строка формы: значение — подпись, одна вложенная секция, hint — подсказка под ней; style narrow — виджет
    не растягивается."""
    _options = frozenset({"hint"})


# --- содержимое ---

class Text(_Element):
    pass


class Badge(_Element):
    """Короткий текст на плашке BADGE (код страны)."""


class Dot(_Element):
    """Индикатор «●» цвета style color."""


class Line(_Element):
    """Разделитель в 1 px."""


class Button(_Element):
    """style kind: "accent" — основное действие, "tool" — без рамки. callback — колбэк, событие, State или Menu.
    icon — значок gui/kit/icons.py слева от текста, hint — подсказка (у кнопки без текста обязательна)."""
    _options = frozenset({"icon", "hint"})


class Power(_Element):
    """Круглая кнопка питания (gui/kit/power.py): style color — цвет, active — свечение. diameter — пиксели;
    big — с подписью и таймером внутри, значение — (подпись, таймер)."""
    _options = frozenset({"diameter", "big", "hint"})


class Toggle(_Element):
    """Переключатель вкл/выкл."""


class Entry(_Element):
    """Значение U.x — ввод пишется в ui (delay — после паузы, мс); D.x — показывает данные, изменение уходит
    в callback. То же у Toggle, Combo, TextBox. focus — фокус при показе, select — текст выделен."""
    _options = frozenset({"placeholder", "delay", "focus", "select"})


class Combo(_Element):
    """options — список значений."""
    _options = frozenset({"options"})


class TextBox(_Element):
    """Многострочное поле. readonly — только вывод; id — имя, по которому владелец получает виджет."""
    _options = frozenset({"focus", "readonly", "id"})


class Toast(_Element):
    """Значение U.x — сообщение поверх содержимого внизу окна; через timeout мс пишет в U.x пустое."""
    _options = frozenset({"timeout"})


class Title(_Element):
    """Заголовок диалога."""


class Actions(_Element):
    """Низ диалога: «Отмена», кнопка callback диалога и строка ошибки — текст, который вернул callback или
    подписчик группы. Значение — текст кнопки."""


class Item(_Element):
    """Пункт меню; с детьми (Item, Sep, Each) — подменю, callback не нужен."""


class Sep(_Element):
    pass
