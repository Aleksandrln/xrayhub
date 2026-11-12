"""Счётчики групп: время работы — с перехода в «работает» (у плашки — пока работает хоть одна группа); объём
трафика — с запуска приложения или сброса, по приращению `Ports.volume` порта группы."""
from __future__ import annotations

import time
from typing import TYPE_CHECKING

from common.texts import T
from gui.kit.theme import GREEN, fmt_pair
from gui.present import group_status

if TYPE_CHECKING:
    from app.controller import Controller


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
        self._seen: dict[str, tuple[int, int, int]] = {}  # id группы → порт и Ports.volume порта при прошлом track

    def track(self, ctrl: Controller) -> None:
        """Сменился порт — счёт идёт с нового, без его прежнего объёма."""
        now = time.monotonic()
        groups = list(ctrl.store.groups)
        self.since = {g.id: self.since.get(g.id, now) for g in groups if group_status(ctrl, g)[1] == GREEN}
        seen, volume = {}, {}
        add_up = add_down = 0
        for g in groups:
            up, down = ctrl.ports.volume.get(g.port, (0, 0))
            port, last_up, last_down = self._seen.get(g.id, (g.port, up, down))
            s_up, s_down = self.volume.get(g.id, (0, 0))
            if port == g.port:
                s_up, s_down = s_up + up - last_up, s_down + down - last_down
                add_up, add_down = add_up + up - last_up, add_down + down - last_down
            seen[g.id], volume[g.id] = (g.port, up, down), (s_up, s_down)
        self._seen, self.volume = seen, volume
        self.total = (self.total[0] + add_up, self.total[1] + add_down)

    def reset(self, group_id: str = "") -> None:
        """Объём группы; без group_id — всех групп и общий."""
        if group_id:
            self.volume.pop(group_id, None)
        else:
            self.volume, self.total = {}, (0, 0)
