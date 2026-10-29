"""Правка в строке группы: порт (карточка и строка автогруппы) или имя (карточка). Открыта одна, ошибка — под
строкой."""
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
    field: str  # port, name
    text: str
    error: str = ""


class FieldEdit:
    def __init__(self, win: MainWindow) -> None:
        self._win = win
        self._draft: _Draft | None = None
        win.bind(win.ui.Groups, edit=self.on_edit, save_edit=self._on_save, cancel_edit=self._on_cancel,
                 edit_typed=self._on_typed)

    def check(self) -> bool:
        """Открыта ли правка; группу удалили — закрывается."""
        if self._draft and not self._win.ctrl.store.groups.get(self._draft.group_id):
            self._draft = None
        return self._draft is not None

    def fields(self, g: Group) -> dict:
        """Поля правки в строке группы g."""
        d = self._draft if self._draft and self._draft.group_id == g.id else None
        return {"editing": d.field if d else "", "draft": d.text if d else "", "error": d.error if d else ""}

    # --- обработчики ---

    def on_edit(self, group_id: str, field: str) -> None:
        """Черновик — текущее значение; у группы без порта — свободный порт."""
        if g := self._win.ctrl.store.groups.get(group_id):
            text = g.name if field == "name" else str(g.port or self._win.ctrl.groups.free_port())
            self._draft = _Draft(g.id, field, text)
            self._win.groups.refresh()

    def _on_save(self, group_id: str, field: str, text: str) -> None:
        text = text.strip()
        err = self._win.ctrl.groups.rename(group_id, text) if field == "name" else self._save_port(group_id, text)
        self._draft = _Draft(group_id, field, text, err) if err else None
        self._win.groups.refresh()

    def _save_port(self, group_id: str, text: str) -> str:
        """Новый порт автогруппы делает её обычной группой: тост с отменой."""
        g = self._win.ctrl.store.groups.get(group_id)
        was_auto, old = bool(g and g.auto), g.port if g else 0
        if err := self._win.ctrl.groups.set_port(group_id, int(text)) if text.isdigit() else T.groups.port_digits:
            return err
        if was_auto:
            promoted(self._win, g, old)
        else:
            self._win.toast(T.groups.port_saved, GREEN)
        return ""

    def _on_cancel(self) -> None:
        self._draft = None
        self._win.groups.refresh()

    def _on_typed(self, group_id: str) -> None:
        """Ввод после ошибки: рамка и текст ошибки снимаются."""
        if self._draft and self._draft.group_id == group_id:
            self._draft.error = ""
            self._win.groups.refresh()
