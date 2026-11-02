"""Панель «Группы»: плашка «включить/выключить все» (состояние, время работы, трафик), один список — карточки обычных
групп, затем сворачиваемый блок «Временные» (автогруппы), и общие колбэки (меню, питание, адрес, раскрытие).
Карточки — `Cards`, автогруппы — `Autos`, меню группы — `GroupMenu`, приложения — `Apps`."""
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
from .menu import GroupMenu
from .edit import FieldEdit
from .shared import address

if TYPE_CHECKING:
    from gui.window import MainWindow


class GroupsPanel:
    def __init__(self, win: MainWindow) -> None:
        self._win = win
        self._since: dict[str, float] = {}  # id группы → time.monotonic() перехода в «работает»
        self._open = ""  # id раскрытой группы: приложения сеткой
        self._edit = FieldEdit(win)
        self._cards = Cards(win, self._edit)
        self.autos = Autos(win, self._edit)
        self._menu = GroupMenu(win, self._edit)
        self._apps = Apps(win)
        g = win.ui.Groups
        g.autos_shown = True
        win.bind(g, power=self._on_power, menu=self._on_menu, switch=self._on_switch,
                 copy=self._on_copy, toggle=self._on_toggle, all_apps=self._on_all_apps, fold_autos=self._on_fold_autos)
        self._timer = slint.Timer()
        self._timer.start(slint.TimerMode.Repeated, timedelta(seconds=1), self._on_tick)

    def refresh(self) -> None:
        """Карточки и строки автогрупп по store: интерфейс получает только изменённые."""
        self._track()
        ctrl, ui = self._win.ctrl, self._win.ui.Groups
        groups = ctrl.store.groups
        manual, auto = groups.manual(), groups.auto()
        picked = self._apps.picked(list(groups))
        ui.empty = not groups
        ui.n_auto = len(auto)
        ui.count = T.groups.count.format(n=len(groups), on=sum(g.enabled for g in groups))
        ui.auto_count = T.groups.auto_count.format(n=len(auto))
        ui.editing = self._edit.check()
        ui.selecting = picked is not None
        ui.picked = len(picked or ())
        ui.picked_text = T.groups.picked.format(n=ui.picked)
        # Пока тянут приложение, строки не обновляются: новая модель чипов пересоздала бы чип под курсором вместе
        # с его нажатием.
        if not ui.drag_app:
            self._cards.show(manual, self._since, picked, self._open)
            self.autos.show(auto, self._since, picked, self._open)
        self._show_power()

    def replaced(self, old: str, new: str) -> None:
        """Автогруппа old слилась с new: раскрытие переходит на new."""
        if self._open == old:
            self._open = new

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
        """Таймеры плашки и карточек; состояния групп обновляют события контроллера. Окно скрыто (в трее) —
        только начало работы групп: время работы после показа окна верное."""
        if self._win.visible:
            self.refresh()
        else:
            self._track()

    def _on_power(self) -> None:
        ctrl = self._win.ctrl
        ctrl.groups.set_all(not any(g.enabled for g in ctrl.store.groups))

    def _on_toggle(self, group_id: str) -> None:
        """Щелчок по строке автогруппы, «ещё N», «свернуть»: другая группа раскрывается (автогруппа ещё и
        выбирается), раскрытая сворачивается."""
        g = self._win.ctrl.store.groups.get(group_id)
        if not g:
            return
        if self._open == group_id:
            self._open = ""
        else:
            self._open = group_id
            if g.auto:
                self.autos.select(group_id)
        self._win.servers.refresh_groups()
        self.refresh()

    def reveal(self, group_id: str) -> None:
        """Прокрутка к карточке группы или строке автогруппы (блок «Временные» раскрывается)."""
        g = self._win.ctrl.store.groups.get(group_id)
        if g and g.auto:
            self._win.ui.Groups.autos_shown = True
        self._win.ui.Groups.reveal = group_id

    def _on_all_apps(self, group_id: str) -> None:
        self._win.show_rules(group_id)

    def _on_fold_autos(self) -> None:
        ui = self._win.ui.Groups
        ui.autos_shown = not ui.autos_shown

    def _on_menu(self, group_id: str) -> None:
        if g := self._win.ctrl.store.groups.get(group_id):
            self._menu.open(g)

    def _on_switch(self, group_id: str, on: bool) -> None:
        self._win.ctrl.groups.set_enabled(group_id, on)
        self.refresh()  # группу без сервера не включить: кнопка остаётся выключенной

    def _on_copy(self, group_id: str) -> None:
        if (g := self._win.ctrl.store.groups.get(group_id)) and g.port:
            self._win.on_copy(f"socks5://{address(g)}")
