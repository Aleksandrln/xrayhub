"""События макета: действия, которые вызываются вне модуля владельца. Владелец подписан на класс
(`subscribe=[Group]`), обработчик — метод `on_класс_событие`: `Group.remove` → `on_group_remove`."""
from __future__ import annotations

from gui.kit.elements import Event


class App:
    """MainWindow."""
    copy = Event()


class Group:
    """GroupsPanel. Данные — элемент группы: id, name, enabled."""
    select = Event()
    toggle = Event()
    add_port = Event()
    remove = Event()
