"""Состояния макета. Класс — группа, в ней активно одно состояние или ни одного. Переключает callback=State
или владелец через switch_to; Switch и Dialog с state=группа показывают по активному, закрытый Dialog —
группа без активного. Результат диалога получает владелец, подписанный на группу (`subscribe=[SubForm]`),
методом `on_группа_состояние`: `SubForm.new` → `on_sub_form_new`."""
from __future__ import annotations

from gui.kit.elements import State, StatesGroup


class Nav(StatesGroup):
    """Страница главного окна."""
    subs = State()
    log = State()
    settings = State()


class SubForm(StatesGroup):
    """Диалог подписки; результат — Subscription."""
    new = State()
    edit = State()


class LinksForm(StatesGroup):
    """Диалог ссылок; результат — текст."""
    add = State()


class PortForm(StatesGroup):
    """Диалог смены порта; результат — номер порта."""
    change = State()


class GroupForm(StatesGroup):
    """Диалог группы; результат — (имя, sub_id подписок целиком)."""
    edit = State()
