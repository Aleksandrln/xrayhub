"""Счётчики групп: время работы — с включения (present.switch_status), отвечает ли сервер — не важно (у плашки — пока
включена хоть одна группа); объём трафика — с запуска приложения или сброса: сумма объёмов за интервал из событий
ядра "stats"."""
from __future__ import annotations

import time
from typing import TYPE_CHECKING

from common.texts import T
from gui.kit.theme import GREEN, fmt_pair
from gui.present import switch_status

if TYPE_CHECKING:
    from collections.abc import Iterable

    from app.controller import Controller
    from app.state.models import Group
    from engine.status import GroupStats


def traffic_cells(speed: tuple[float, float] | None, volume: tuple[int, int]) -> list[str]:
    """Ячейки TrafficBox по рядам — отправлено, получено, общая единица (стрелки — в разметке): скорость (None —
    группа не работает, ряд пустой) над объёмом."""
    top = ["", "", ""]
    if speed:
        up, down, unit = fmt_pair(*speed)
        top = [up, down, T.units.speed.format(size=unit)]
    return [*top, *fmt_pair(*volume)]


class Counters:
    def __init__(self) -> None:
        self.since: dict[str, float] = {}  # id включённой группы → time.monotonic() включения
        self.volume: dict[str, tuple[int, int]] = {}  # id группы → отправлено и получено
        self.total = (0, 0)  # отправлено и получено всеми группами, в том числе удалёнными

    def track(self, ctrl: Controller) -> None:
        now = time.monotonic()
        self.since = {g.id: self.since.get(g.id, now) for g in ctrl.store.groups
                      if switch_status(ctrl, g)[1] == GREEN}

    def add(self, groups: Iterable[Group], stats: dict[str, GroupStats]) -> None:
        """stats — объём групп за интервал (Ports.stats)."""
        for g in groups:
            if s := stats.get(g.id):
                up, down = self.volume.get(g.id, (0, 0))
                self.volume[g.id] = (up + s.up_bytes, down + s.down_bytes)
                self.total = (self.total[0] + s.up_bytes, self.total[1] + s.down_bytes)

    def reset(self, group_id: str = "") -> None:
        """Объём группы; без group_id — всех групп и общий."""
        if group_id:
            self.volume.pop(group_id, None)
        else:
            self.volume, self.total = {}, (0, 0)
