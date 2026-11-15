"""Список групп."""
from __future__ import annotations

from .models import Group


class GroupList(list[Group]):
    def get(self, group_id: str) -> Group | None:
        return next((g for g in self if g.id == group_id), None)

    def delete(self, group_id: str) -> None:
        self[:] = [g for g in self if g.id != group_id]

    def near(self, g: Group) -> tuple[Group | None, Group | None]:
        """Соседние группы: выше и ниже, None — нет."""
        i = self.index(g)
        return (self[i - 1] if i else None), (self[i + 1] if i + 1 < len(self) else None)

    def swap(self, a: Group, b: Group) -> None:
        i, j = self.index(a), self.index(b)
        self[i], self[j] = b, a

    def unique_name(self, name: str) -> str:
        """Имя группы; занятое получает номер: «Группа (2)»."""
        names = {g.name for g in self}
        base, i = name, 2
        while name in names:
            name, i = f"{base} ({i})", i + 1
        return name
