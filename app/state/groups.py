"""Список групп: обычные и автогруппы."""
from __future__ import annotations

from .models import Group


class GroupList(list[Group]):
    def get(self, group_id: str) -> Group | None:
        return next((g for g in self if g.id == group_id), None)

    def delete(self, group_id: str) -> None:
        self[:] = [g for g in self if g.id != group_id]

    def manual(self) -> list[Group]:
        return [g for g in self if not g.auto]

    def auto(self) -> list[Group]:
        return [g for g in self if g.auto]

    def unique_name(self, name: str) -> str:
        """Имя обычной группы; занятое получает номер: «Группа (2)»."""
        names = {g.name for g in self.manual()}
        base, i = name, 2
        while name in names:
            name, i = f"{base} ({i})", i + 1
        return name
