"""Список групп: обычные и автогруппы."""
from __future__ import annotations

from collections.abc import Iterable, Iterator

from .models import Group


class GroupList:
    """Группы в порядке показа, поиск по id — через словарь. Обход идёт по копии: Store.save читает список
    из фонового потока, а обход живого dict, который меняется, падает."""

    def __init__(self, groups: Iterable[Group] = ()) -> None:
        self._by_id = {g.id: g for g in groups}

    def __iter__(self) -> Iterator[Group]:
        return iter(list(self._by_id.values()))

    def __len__(self) -> int:
        return len(self._by_id)

    def get(self, group_id: str) -> Group | None:
        return self._by_id.get(group_id)

    def append(self, g: Group) -> None:
        self._by_id[g.id] = g

    def insert(self, i: int, g: Group) -> None:
        items = list(self._by_id.values())
        items.insert(i, g)
        self._by_id = {x.id: x for x in items}

    def index(self, g: Group) -> int:
        return list(self._by_id).index(g.id)

    def remove(self, group_id: str) -> None:
        self._by_id.pop(group_id, None)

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
