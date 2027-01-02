"""Сообщения о группах, рабочий сервер которых не отвечает: тост в окне программы (DownToast в down.slint) или
окно-уведомление в углу экрана, поверх других программ (DownNotice там же)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from types import ModuleType
from typing import TYPE_CHECKING

import slint

from app.services.health import Health
from app.state.models import Group
from common import winapi, winpopup
from common.parser.models import Server
from common.texts import T
from .kit import ui
from .kit.flags import flag
from .kit.theme import ping_text, plain_name, split_flag
from .present import group_title

if TYPE_CHECKING:
    from .window import MainWindow

_ROWS = 5   # групп в сообщении, больше — «ещё N»
_SHOWN = timedelta(seconds=10)
_LINGER = timedelta(seconds=2)   # ещё столько — после того, как курсор ушёл с уведомления


@dataclass(frozen=True)
class _DownGroup:
    """Рабочий сервер группы не отвечает: server — он; spare — самый быстрый из остальных и его пинг, None — замены нет
    или группа с замком."""
    group: Group
    server: Server
    spare: tuple[int, Server] | None

    @property
    def key(self) -> tuple[str, str, str]:
        """Меняется — сообщение пора перерисовать; новый пинг той же замены — не повод."""
        return self.group.id, self.server.id, self.spare[1].id if self.spare else ""

    @property
    def card(self) -> dict:
        """Поля DownCard (down.slint)."""
        card = {"id": self.group.id, "group": group_title(self.group), "name": plain_name(self.server.name),
                "flag": flag(split_flag(self.server.name)[0]), "spare": "", "spare_flag": flag(""), "ping": "",
                "ping_tone": "", "note": T.health.locked if self.group.locked else T.health.no_spare}
        if self.spare:
            ms, srv = self.spare
            ping, tone = ping_text(ms)
            card |= {"spare": plain_name(srv.name), "spare_flag": flag(split_flag(srv.name)[0]), "ping": ping,
                     "ping_tone": tone}
        return card


class _DownGroups:
    """Группы одного сообщения, пусто — оно скрыто. Своя строка у каждой: замена у каждой своя, даже если сервер
    общий. Сменили сервер или он снова отвечает — строки нет."""

    def __init__(self, win: MainWindow) -> None:
        self._win = win
        self._rows: list[_DownGroup] = []

    def __bool__(self) -> bool:
        return bool(self._rows)

    def update(self) -> bool:
        """Взять нынешние; False — те же группы и замены, перерисовывать нечего."""
        ctrl, was = self._win.ctrl, self._rows
        self._rows = [_DownGroup(g, srv, None if g.locked else ctrl.probe.spare(g)) for g in ctrl.store.groups
                      if ctrl.health.state(g.working) == Health.DOWN and g in ctrl.health.groups(g.working)
                      and (srv := ctrl.store.catalog.resolve(g))]
        return [x.key for x in was] != [x.key for x in self._rows]

    def clear(self) -> None:
        self._rows = []

    def model(self) -> slint.ListModel:
        """[DownView] (down.slint)."""
        more = len(self._rows) - _ROWS
        return ui.model([{"cards": [x.card for x in self._rows[:_ROWS]],
                          "more": T.groups.more.format(n=more) if more > 0 else ""}] if self._rows else [])

    def switch(self, group_id: str) -> bool:
        """Перевести группу на замену; False — её нет."""
        if spare := next((x.spare for x in self._rows if x.group.id == group_id), None):
            self._win.ctrl.groups.pick(group_id, spare[1].id)
            self._win.show_group(group_id)
        return bool(spare)


class _Notice:
    """Окно-уведомление: одно на программу, все неотвечающие группы — в нём. Кнопка с заменой меняет сервер, не
    открывая главное окно, «Открыть» — on_open(id группы)."""

    def __init__(self, win: MainWindow, module: ModuleType, on_open: Callable[[str], None]) -> None:
        self._win, self._module, self._on_open = win, module, on_open
        self._ui = None   # окно создаётся при первом показе
        self._popup = winpopup.Popup()
        self._timer = slint.Timer()
        self._groups = _DownGroups(win)

    def show(self) -> None:
        """Показать или обновить; отсчёт времени — заново."""
        shown = bool(self._groups)
        self._groups.update()
        if self._groups:
            self._draw()
            self._timer.start(slint.TimerMode.SingleShot, _SHOWN, self._on_timeout)
            if not shown:
                self._popup.watch(self._ui.tall)
                self._ui.show()
        elif shown:
            self._close()

    def refresh(self) -> None:
        """Группы изменились: показанное — обновить, скрытое не появляется."""
        if self._groups and self._groups.update():
            if self._groups:
                self._draw()
            else:
                self._close()

    def hide(self) -> None:
        if self._groups:
            self._groups.clear()
            self._close()

    def _draw(self) -> None:
        if not self._ui:
            self._ui = self._module.DownNotice()
            self._ui.framed = not winpopup.ROUNDED
            self._win.bind(self._ui, act=self._on_act, open=self._on_open, dismiss=self._on_dismiss)
        ui.retranslate(self._ui)
        self._ui.views = self._groups.model()

    def _close(self) -> None:
        """Главное окно скрыто — цикл событий завершается, MainWindow.run запускает его снова."""
        self._timer.stop()
        self._popup.unwatch()
        self._ui.hide()

    def _on_timeout(self) -> None:
        if self._popup.hovered():
            self._timer.start(slint.TimerMode.SingleShot, _LINGER, self._on_timeout)
        else:
            self.hide()

    def _on_dismiss(self) -> None:
        self.hide()

    def _on_act(self, group_id: str) -> None:
        """Строка группы исчезает, остальные остаются."""
        if self._groups.switch(group_id):
            self.refresh()


class DownAlerts:
    """Где сообщить о неотвечающих группах: пользователь в окне программы — тост, в другой программе — уведомление.
    Настройка «Уведомлять, если сервер не отвечает» (notify_down) выключает и то и другое."""

    def __init__(self, win: MainWindow, module: ModuleType) -> None:
        self._win = win
        self._toast = _DownGroups(win)
        self._notice = _Notice(win, module, self.open)
        self._held = False    # экран занят: сообщить, когда освободится
        self._front = False   # окно впереди других программ
        self._remind = False  # пользователь перешёл в окно: напомнить
        win.bind(win.ui.Status, down_act=self._on_act, down_open=self._on_open)

    def tell(self) -> None:
        """Рабочий сервер групп перестал отвечать. Экран занят (игра, видео, блокировка) — уведомление ждёт."""
        self._held = False
        if self._in_front():
            self._show_toast()
        elif self._win.ctrl.store.settings.notify_down:
            self._held = winpopup.busy()
            if not self._held:
                self._notice.show()

    def tell_held(self) -> None:
        """Отложенное уведомление, если экран освободился."""
        if self._held:
            self.tell()

    def watch_front(self) -> None:
        """На каждом такте опроса. Пользователь перешёл в окно, а неотвечающие группы остались — тост о них вместо
        уведомления, после уже показанного тоста."""
        was, self._front = self._front, self._in_front()
        if self._front and not was:
            self._notice.hide()
            self._remind = True
        if self._front and self._remind and not self._win.ui.Status.toast:
            self._remind = False
            self._show_toast()

    def open(self, group_id: str) -> None:
        """Окно программы с этой группой и тостом."""
        self._win.bring_up()
        self._win.show_group(group_id)
        self._show_toast()

    def refresh(self) -> None:
        """Группы изменились: в показанных тосте и уведомлении остаются только неотвечающие."""
        self._notice.refresh()
        if self._toast and self._toast.update():
            self._draw_toast()

    def hide_notice(self) -> None:
        self._notice.hide()

    def clear_toast(self) -> None:
        if self._toast:
            self._toast.clear()
            self._draw_toast()

    def _in_front(self) -> bool:
        return self._win.visible and winapi.in_front()

    def _show_toast(self) -> None:
        """Тост, если есть о ком; прежний тост окна уходит, время показа — как у него."""
        if not self._win.ctrl.store.settings.notify_down:
            return
        groups = _DownGroups(self._win)
        if groups.update():
            self._win.toast("")
            self._toast = groups
            self._draw_toast()

    def _draw_toast(self) -> None:
        self._win.ui.Status.down = self._toast.model()

    def _on_act(self, group_id: str) -> None:
        if self._toast.switch(group_id):
            self.refresh()

    def _on_open(self, group_id: str) -> None:
        """Щелчок по тосту мимо кнопки."""
        self._win.show_group(group_id)
