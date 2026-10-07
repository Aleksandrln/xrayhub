"""Диалог «Сведения»: подписи и значения; значок у строки копирует значение, «Копировать всё» — все строки."""
from __future__ import annotations

from typing import TYPE_CHECKING

from gui.kit.texts import T
from gui.kit.ui import Rows

if TYPE_CHECKING:
    from gui.window import MainWindow
    from .layer import Dialogs

_VISIBLE = 600  # значение длиннее обрезается на экране, копируется целиком


class InfoDialog:
    def __init__(self, win: MainWindow, layer: Dialogs) -> None:
        self._win = win
        self._g = win.ui.Dialogs
        self._layer = layer
        self._items: list[tuple[str, str]] = []
        self._rows = Rows()
        self._g.info_rows = self._rows
        win.bind(self._g, info_copy=self._on_copy)

    def open(self, title: str, items: list[tuple[str, str]]) -> None:
        """items — (подпись, значение); пустые значения не показываются."""
        self._layer.open("info", title, T.info_dialog.copy_all, self._on_copy_all)
        self.update(items)

    def update(self, items: list[tuple[str, str]], error: str = "") -> None:
        """Новые значения открытого диалога; error — строка под значениями."""
        self._items = [(k, v) for k, v in items if v]
        self._rows.show([{"label": k, "value": v if len(v) <= _VISIBLE else v[:_VISIBLE] + "…"}
                         for k, v in self._items])
        self._g.error = error

    # --- обработчики ---

    def _on_copy(self, index: int) -> None:
        if 0 <= index < len(self._items):
            self._win.on_copy(self._items[index][1])

    def _on_copy_all(self) -> None:
        self._win.on_copy("\n".join(f"{k}: {v}" for k, v in self._items))
