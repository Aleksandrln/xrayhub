"""Сессии групп: с перехода в «работает» — время и объём трафика порта (`Ports.volume`); сессия плашки — пока
работает хоть одна группа."""
from __future__ import annotations

import time
from typing import TYPE_CHECKING

from gui.kit.theme import GREEN
from gui.present import group_status

if TYPE_CHECKING:
    from app.controller import Controller


class Sessions:
    def __init__(self) -> None:
        self.since: dict[str, float] = {}  # id группы → time.monotonic() перехода в «работает»
        self.volume: dict[str, tuple[int, int]] = {}  # id группы → отправлено и получено за сессию
        self.total = (0, 0)  # отправлено и получено работающими группами за сессию плашки
        self._seen: dict[str, tuple[int, int, int]] = {}  # id группы → порт и Ports.volume порта при прошлом track

    def track(self, ctrl: Controller) -> None:
        """Объём — по приращению Ports.volume порта; сменился порт — счёт идёт с нового, без его прежнего объёма."""
        now = time.monotonic()
        running = [g for g in ctrl.store.groups if group_status(ctrl, g)[1] == GREEN]
        self.since = {g.id: self.since.get(g.id, now) for g in running}
        seen, volume = {}, {}
        add_up = add_down = 0
        for g in running:
            up, down = ctrl.ports.volume.get(g.port, (0, 0))
            port, last_up, last_down = self._seen.get(g.id, (g.port, up, down))
            s_up, s_down = self.volume.get(g.id, (0, 0))
            if port == g.port:
                s_up, s_down = s_up + up - last_up, s_down + down - last_down
                add_up, add_down = add_up + up - last_up, add_down + down - last_down
            seen[g.id], volume[g.id] = (g.port, up, down), (s_up, s_down)
        self._seen, self.volume = seen, volume
        self.total = (self.total[0] + add_up, self.total[1] + add_down) if running else (0, 0)
