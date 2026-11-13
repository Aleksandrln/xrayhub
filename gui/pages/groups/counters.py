"""Счётчики групп: время работы — с перехода в «работает» (у плашки — пока работает хоть одна группа); объём
трафика — с запуска приложения или сброса: сумма объёмов за интервал из событий ядра "stats" по порту группы."""
from __future__ import annotations

import time
from typing import TYPE_CHECKING

from common.texts import T
from gui.kit.theme import GREEN, fmt_pair
from gui.present import group_status

if TYPE_CHECKING:
    from collections.abc import Iterable

    from app.controller import Controller
    from app.state.models import Group


def traffic_cells(speed: tuple[float, float] | None, volume: tuple[int, int]) -> list[str]:
    """Ячейки TrafficBox по рядам — ↑, ↓, общая единица: скорость (None — группа не работает, ряд пустой) над
    объёмом."""
    top = ["", "", ""]
    if speed:
        up, down, unit = fmt_pair(*speed)
        top = [T.groups.up.format(value=up), T.groups.down.format(value=down), T.units.speed.format(size=unit)]
    up, down, unit = fmt_pair(*volume)
    return [*top, T.groups.up.format(value=up), T.groups.down.format(value=down), unit]


class Counters:
    def __init__(self) -> None:
        self.since: dict[str, float] = {}  # id работающей группы → time.monotonic() перехода в «работает»
        self.volume: dict[str, tuple[int, int]] = {}  # id группы → отправлено и получено
        self.total = (0, 0)  # отправлено и получено всеми группами, в том числе удалёнными

    def track(self, ctrl: Controller) -> None:
        now = time.monotonic()
        self.since = {g.id: self.since.get(g.id, now) for g in ctrl.store.groups if group_status(ctrl, g)[1] == GREEN}

    def add(self, groups: Iterable[Group], ports: dict[int, dict]) -> None:
        """ports — объём портов за интервал (Ports.stats): к группе — по её текущему порту."""
        for g in groups:
            if s := ports.get(g.port):
                up, down = self.volume.get(g.id, (0, 0))
                self.volume[g.id] = (up + s["up_bytes"], down + s["down_bytes"])
                self.total = (self.total[0] + s["up_bytes"], self.total[1] + s["down_bytes"])

    def reset(self, group_id: str = "") -> None:
        """Объём группы; без group_id — всех групп и общий."""
        if group_id:
            self.volume.pop(group_id, None)
        else:
            self.volume, self.total = {}, (0, 0)
