"""Панель «Группы»: плашка «включить/выключить все» (состояние, время работы, трафик), вкладки и общие колбэки строк
(меню, питание, копирование адреса). Карточки — `Cards`, автогруппы — `Autos`, их приложения — `Apps`."""
from __future__ import annotations

import time
from datetime import timedelta
from typing import TYPE_CHECKING

import slint

from gui.kit.texts import T
from gui.kit.theme import ACCENT, GREEN, GREY, MUTED, RED, YELLOW, fmt_clock, fmt_speed
from gui.present import group_status
from .apps import Apps
from .autos import Autos
from .cards import Cards
from .port import PortEdit
from .shared import address

if TYPE_CHECKING:
    from gui.window import MainWindow


class GroupsPanel:
    def __init__(self, win: MainWindow) -> None:
        self._win = win
        self._since: dict[str, float] = {}  # id группы → time.monotonic() перехода в «работает»
        self._port = PortEdit(win)
        self._cards = Cards(win, self._port)
        self.autos = Autos(win, self._port)
        self._apps = Apps(win)
        g = win.ui.Groups
        g.tab = "groups"
        win.bind(g, power=self._on_power, show_tab=self.on_show_tab, menu=self._on_menu, switch=self._on_switch,
                 copy=self._on_copy)
        self._timer = slint.Timer()
        self._timer.start(slint.TimerMode.Repeated, timedelta(seconds=1), self._on_tick)

    def refresh(self) -> None:
        """Карточки и строки автогрупп по store: интерфейс получает только изменённые."""
        self._track()
        store, ui = self._win.ctrl.store, self._win.ui.Groups
        manual, auto = store.manual_groups(), store.auto_groups()
        picked = self._apps.picked(auto)
        ui.empty = not manual
        ui.n_groups, ui.n_auto = len(manual), len(auto)
        ui.count = T.groups.count.format(n=len(manual), on=sum(g.enabled for g in manual))
        ui.auto_count = T.groups.auto_count.format(n=len(auto), on=sum(g.enabled for g in auto))
        ui.port_editing = self._port.check()
        ui.selecting = picked is not None
        ui.picked = len(picked or ())
        ui.picked_text = T.groups.picked.format(n=ui.picked)
        self._cards.show(manual, self._since)
        # Пока тянут приложение, строки автогрупп не обновляются: новая модель чипов пересоздала бы чип под
        # курсором вместе с его нажатием.
        if not ui.drag_app:
            self.autos.show(auto, picked)
        self._show_power()

    def _track(self) -> None:
        ctrl, now = self._win.ctrl, time.monotonic()
        running = {g.id for g in ctrl.store.groups if group_status(ctrl, g)[1] == GREEN}
        self._since = {gid: self._since.get(gid, now) for gid in running}

    def _show_power(self) -> None:
        """Плашка: состояние, время работы, сколько включённых групп (обычных и авто) работает, их трафик."""
        ctrl, groups, ui = self._win.ctrl, self._win.ctrl.store.groups, self._win.ui.Groups
        enabled = [g for g in groups if g.enabled]
        running = T.groups.running.format(n=len(self._since), total=len(enabled))
        if self._since:
            tone, caption = ACCENT, T.power.on
            clock = fmt_clock(time.monotonic() - min(self._since.values()))
        else:
            tones = {group_status(ctrl, g)[1] for g in enabled}
            tone, caption = (GREY, T.power.off) if not tones else (RED, T.power.error) if tones == {RED} \
                else (YELLOW, T.power.wait)
            clock = fmt_clock(0)
        ui.power_tone, ui.power_on, ui.state = tone, bool(self._since), caption
        ui.timer, ui.timer_tone = f"{clock} · {running}", tone if tone != GREY else MUTED
        stats = [s for g in groups if g.id in self._since and (s := ctrl.ports.stats.get(g.port))]
        up, down = sum(s["up"] for s in stats), sum(s["down"] for s in stats)
        ui.up = T.groups.up.format(speed=fmt_speed(up)) if stats else ""
        ui.down = T.groups.down.format(speed=fmt_speed(down)) if stats else ""

    # --- обработчики ---

    def _on_tick(self) -> None:
        """Таймеры плашки и карточек; состояния групп обновляют события контроллера."""
        self.refresh()

    def _on_power(self) -> None:
        ctrl = self._win.ctrl
        ctrl.set_all(not any(g.enabled for g in ctrl.store.groups))

    def on_show_tab(self, key: str) -> None:
        """Щелчок по вкладке завершает режим выбора и сворачивает автогруппу; переход на другую вкладку ещё и снимает
        выбор группы: у клика по списку серверов цели нет, пока её не выберут."""
        if key != self._win.ui.Groups.tab:
            self._win.ctrl.select_group("")
        self._win.ui.Groups.tab = key
        self._apps.stop()
        self.autos.collapse()
        self.refresh()
        self._win.servers.refresh_groups()

    def _on_menu(self, group_id: str) -> None:
        if g := self._win.ctrl.store.group(group_id):
            (self.autos if g.auto else self._cards).menu(g)

    def _on_switch(self, group_id: str, on: bool) -> None:
        self._win.ctrl.set_group_enabled(group_id, on)
        self.refresh()  # группу без сервера не включить: кнопка остаётся выключенной

    def _on_copy(self, group_id: str) -> None:
        if (g := self._win.ctrl.store.group(group_id)) and g.port:
            self._win.on_copy(f"socks5://{address(g)}")
