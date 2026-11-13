"""Панель «Группы»: плашка «включить/выключить все» (состояние, время работы, трафик), один список — карточки обычных
групп, затем сворачиваемый блок «Временные» (автогруппы), и общие колбэки (меню, питание, адрес, раскрытие).
Карточки — `Cards`, автогруппы — `Autos`, меню группы — `GroupMenu`, приложения — `Apps`, время работы и объём
трафика — `Counters`."""
from __future__ import annotations

import time
from datetime import timedelta
from typing import TYPE_CHECKING

import slint

from app.state.models import Group
from common.texts import T
from gui.kit.theme import ACCENT, GREY, MUTED, RED, YELLOW, fmt_clock
from gui.kit.ui import SEARCH_PAUSE
from gui.present import group_status
from .apps import Apps
from .autos import Autos
from .cards import Cards
from .menu import GroupMenu
from .counters import Counters, traffic_cells
from .edit import FieldEdit
from .shared import address

if TYPE_CHECKING:
    from app.controller import Controller
    from gui.window import MainWindow


def _matches(ctrl: Controller, g: Group, query: str) -> bool:
    """Поиск групп: имя, порт, серверы (и ненайденные в подписках — по имени ссылки), приложения."""
    names = [g.name, str(g.port or ""), *(r.name for r in g.refs), *(s.name for s in ctrl.store.catalog.servers_of(g)),
             *ctrl.store.rules.apps_of(g.id)]
    return any(query in n.casefold() for n in names)


class GroupsPanel:
    def __init__(self, win: MainWindow) -> None:
        self._win = win
        self._counters = Counters()
        self._open = ""  # id раскрытой группы: приложения сеткой
        self._edit = FieldEdit(win)
        self._cards = Cards(win, self._edit)
        self.autos = Autos(win, self._edit)
        self._apps = Apps(win)
        self._menu = GroupMenu(win, self._edit, self._apps)
        self._group_query = ""  # поиск групп, casefold
        g = win.ui.Groups
        g.autos_shown = True
        win.bind(g, power=self._on_power, menu=self._on_menu, switch=self._on_switch, copy=self._on_copy,
                 toggle=self._on_toggle, all_apps=self._on_all_apps, fold_autos=self._on_fold_autos,
                 search_edited=self._on_search, reset_volume=self._on_reset_volume)
        self._search_timer = slint.Timer()
        self._timer = slint.Timer()
        self._timer.start(slint.TimerMode.Repeated, timedelta(seconds=1), self._on_tick)

    def refresh(self) -> None:
        """Карточки и строки автогрупп по store и поиску: интерфейс получает только изменённые."""
        self._counters.track(self._win.ctrl)
        ctrl, ui = self._win.ctrl, self._win.ui.Groups
        groups = ctrl.store.groups
        shown = [g for g in groups if _matches(ctrl, g, self._group_query)] if self._group_query else list(groups)
        manual, auto = [g for g in shown if not g.auto], [g for g in shown if g.auto]
        picked = self._apps.picked(list(groups))
        ui.empty = not groups
        ui.none_found = bool(groups) and not shown
        ui.n_auto = len(auto)
        ui.auto_count = T.groups.auto_count.format(n=len(auto))
        ui.editing = self._edit.check()
        ui.selecting = picked is not None
        ui.picked = len(picked or ())
        ui.picked_text = T.groups.picked.format(n=ui.picked)
        # Пока тянут приложение, строки не обновляются: новая модель чипов пересоздала бы чип под курсором вместе
        # с его нажатием.
        if not ui.drag_app:
            self._cards.show(manual, self._counters, picked, self._open)
            self.autos.show(auto, self._counters.since, picked, self._open)
        self._show_power()

    def clear_search(self) -> None:
        """Новая группа и переход к группе не скрываются поиском."""
        if self._group_query:
            self._group_query = self._win.ui.Groups.search = ""
            self.refresh()

    def replaced(self, old: str, new: str) -> None:
        """Автогруппа old слилась с new: раскрытие переходит на new."""
        if self._open == old:
            self._open = new

    def _show_power(self) -> None:
        """Плашка: состояние, время работы, сколько включённых групп (обычных и авто) работает, их скорость; объём
        всех групп с запуска приложения или сброса."""
        ctrl, groups, ui = self._win.ctrl, self._win.ctrl.store.groups, self._win.ui.Groups
        enabled = [g for g in groups if g.enabled]
        since = self._counters.since
        running = T.groups.running.format(n=len(since), total=len(enabled))
        if since:
            tone, caption = ACCENT, T.power.on
            clock = fmt_clock(time.monotonic() - min(since.values()))
        else:
            tones = {group_status(ctrl, g)[1] for g in enabled}
            tone, caption = (GREY, T.power.off) if not tones else (RED, T.power.error) if tones == {RED} \
                else (YELLOW, T.power.wait)
            clock = fmt_clock(0)
        ui.power_tone, ui.power_on, ui.state = tone, bool(since), caption
        ui.timer, ui.timer_tone = f"{clock} · {running}", tone if tone != GREY else MUTED
        stats = [s for g in groups if g.id in since and (s := ctrl.ports.stats.get(g.port))]
        up, down = sum(s["up"] for s in stats), sum(s["down"] for s in stats)
        sent, got = self._counters.total
        ui.traffic = slint.ListModel(traffic_cells((up, down) if stats else None, (sent, got))
                                     if stats or sent or got else [])

    # --- обработчики ---

    def _on_tick(self) -> None:
        """Таймеры плашки и карточек; состояния групп обновляют события контроллера. Окно скрыто (в трее) —
        только начало работы групп: время работы после показа окна верное."""
        if self._win.visible:
            self.refresh()
        else:
            self._counters.track(self._win.ctrl)

    def add_traffic(self, ports: dict[int, dict]) -> None:
        """Объём за интервал из события ядра "stats" (Ports.stats)."""
        self._counters.add(self._win.ctrl.store.groups, ports)

    def _on_reset_volume(self, group_id: str) -> None:
        """Объём группы; "" — плашка: всех групп."""
        self._counters.reset(group_id)
        self.refresh()

    def _on_search(self, _text: str) -> None:
        self._search_timer.start(slint.TimerMode.SingleShot, SEARCH_PAUSE, self._on_search_pause)

    def _on_search_pause(self) -> None:
        self._group_query = self._win.ui.Groups.search.strip().casefold()
        self.refresh()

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
        if g and self._group_query and not _matches(self._win.ctrl, g, self._group_query):
            self.clear_search()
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
