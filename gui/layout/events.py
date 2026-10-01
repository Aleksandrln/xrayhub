"""События макета: действия, которые вызываются вне модуля владельца. Владелец подписан на класс
(`subscribe=[Port]`), обработчик — метод `on_класс_событие`: `Port.remove` → `on_port_remove`."""
from __future__ import annotations

from gui.kit.elements import Event


class App:
    """MainWindow."""
    copy = Event()


class Port:
    """PortsPanel. Данные — элемент привязки: id, enabled, socks, http."""
    toggle = Event()
    remove = Event()
