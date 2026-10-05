"""Правка порта на карточке группы и в строке автогруппы: открыта одна, ошибка — под полем."""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.state.models import Group
from gui.kit.texts import T
from gui.kit.theme import GREEN
from .shared import promoted

if TYPE_CHECKING:
    from gui.window import MainWindow


@dataclass
class _Draft:
    group_id: str
    text: str
    error: str = ""


class PortEdit:
    def __init__(self, win: MainWindow) -> None:
        self._win = win
        self._draft: _Draft | None = None
        win.bind(win.ui.Groups, edit_port=self.on_edit, save_port=self._on_save, cancel_port=self._on_cancel,
                 port_typed=self._on_typed)

    def check(self) -> bool:
        """Открыта ли правка; группу удалили — закрывается."""
        if self._draft and not self._win.ctrl.store.groups.get(self._draft.group_id):
            self._draft = None
        return self._draft is not None

    def fields(self, g: Group) -> dict:
        """Поля правки в строке группы g."""
        d = self._draft if self._draft and self._draft.group_id == g.id else None
        return {"editing": bool(d), "draft": d.text if d else "", "port_error": d.error if d else ""}

    # --- обработчики ---

    def on_edit(self, group_id: str) -> None:
        """У группы без порта черновик — свободный порт."""
        if g := self._win.ctrl.store.groups.get(group_id):
            self._draft = _Draft(g.id, str(g.port or self._win.ctrl.groups.free_port()))
            self._win.groups.refresh()

    def _on_save(self, group_id: str, text: str) -> None:
        """Новый порт автогруппы делает её обычной группой: тост с отменой."""
        text = text.strip()
        g = self._win.ctrl.store.groups.get(group_id)
        was_auto, old = bool(g and g.auto), g.port if g else 0
        err = self._win.ctrl.groups.set_port(group_id, int(text)) if text.isdigit() else T.groups.port_digits
        if err:
            self._draft = _Draft(group_id, text, err)
        else:
            self._draft = None
            if was_auto:
                promoted(self._win, g, old)
            else:
                self._win.toast(T.groups.port_saved, GREEN)
        self._win.groups.refresh()

    def _on_cancel(self) -> None:
        self._draft = None
        self._win.groups.refresh()

    def _on_typed(self, group_id: str) -> None:
        """Ввод после ошибки: рамка и текст ошибки снимаются."""
        if self._draft and self._draft.group_id == group_id:
            self._draft.error = ""
            self._win.groups.refresh()
