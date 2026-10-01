"""Составные секции: подкласс элемента только заполняет его аргументы или детей, рендерер видит базовый элемент."""
from __future__ import annotations

from magic_filter import MagicFilter

from gui.kit.elements import Dot, Tab, Text
from gui.kit.theme import ping_text
from . import styles as s
from .styles import tone


class Status(Dot):
    """Точка цвета тона: `Status(D.tone)`."""

    def __init__(self, value: MagicFilter, *, style: dict[str, object] | None = None, **kw) -> None:
        super().__init__(style={"color": tone(value)} | (style or {}), **kw)


class Ping(Text):
    """Задержка сервера — значение из ctrl.pings: текст и цвет по theme.ping_text."""

    def __init__(self, value: MagicFilter, *, style: dict[str, object] | None = None, **kw) -> None:
        shown = value.func(ping_text)
        super().__init__(shown[0], style={"color": shown[1]} | (style or {}), **kw)


class NavTab(Tab):
    """Вкладка навигации: крупный значок и подпись под ним — `NavTab("☰", "Подписки", callback=Nav.subs)`."""

    def __init__(self, icon: str, caption: str, **kw) -> None:
        super().__init__(**kw)
        self.children = (Text(icon, style=s.tab_icon), Text(caption, style=s.tab_caption))
