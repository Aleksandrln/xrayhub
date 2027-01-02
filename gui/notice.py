"""Сообщения о группах, рабочий сервер которых не отвечает: тост в окне программы (DownToast в down.slint) или
окно-уведомление в углу экрана, поверх других программ (DownNotice там же)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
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
    """Рабочий сервер группы не отвечает: server — он, was_free — был в свободном слоте. other — самый быстрый из
    остальных и его пинг, None — замены нет или группа с замком; left — с server уже ушли, other — куда."""
    group: Group
    server: Server
    was_free: bool
    other: tuple[int | None, Server] | None
    left: bool = False

    @property
    def key(self) -> tuple[str, str, str, bool]:
        """Меняется — сообщение пора перерисовать; новый пинг той же замены — не повод."""
        return self.group.id, self.server.id, self.other[1].id if self.other else "", self.left

    @property
    def card(self) -> dict:
        """Поля DownCard (down.slint)."""
        ms, other = self.other or (False, None)
        ping, tone = ping_text(ms)
        return {"id": self.group.id, "group": group_title(self.group), "name": plain_name(self.server.name),
                "flag": flag(split_flag(self.server.name)[0]), "left": self.left,
                "other": plain_name(other.name) if other else "",
                "other_flag": flag(split_flag(other.name)[0] if other else ""), "ping": ping, "ping_tone": tone,
                "note": T.health.locked if self.group.locked else T.health.no_spare}


class _DownGroups:
    """Группы сообщения, одни на тост и уведомление. Своя строка у каждой: замена у каждой своя, даже если сервер
    общий. С неотвечающего сервера ушли — строка остаётся, чтобы на него можно было вернуться; вернулись — она снова
    прежняя, пока проверка не покажет, что сервер отвечает."""

    def __init__(self, win: MainWindow) -> None:
        self._win = win
        self._rows: list[_DownGroup] = []

    def __bool__(self) -> bool:
        return bool(self._rows)

    @property
    def left(self) -> bool:
        """С какого-то из неотвечающих серверов ушли."""
        return any(x.left for x in self._rows)

    def update(self) -> bool:
        """Взять нынешние; False — те же группы и серверы, перерисовывать нечего."""
        was = {x.group.id: x for x in self._rows}
        keys = [x.key for x in self._rows]
        self._rows = [x for g in self._win.ctrl.store.groups if (x := self._group(g, was.get(g.id)))]
        return keys != [x.key for x in self._rows]

    def _group(self, g: Group, was: _DownGroup | None) -> _DownGroup | None:
        ctrl = self._win.ctrl
        if not g.enabled or not (srv := ctrl.store.catalog.resolve(g)):
            return None
        same = was is not None and was.server.id == srv.id
        # прежняя строка — и пока ядро переводит группу на возвращённый сервер, и пока он проверяется
        if self._down(g) or same and ctrl.health.state(srv.id) in (Health.DOWN, Health.CHECKING):
            return _DownGroup(g, srv, g.free is not None and g.free.server_id == srv.id,
                              None if g.locked else ctrl.probe.spare(g))
        if not was or same or g.locked or not ctrl.store.catalog.find(ctrl.store.catalog.ref(was.server)):
            return None
        if not (was.was_free or g.ref(was.server.id)):
            return None   # закреплённый убрали из группы: возвращать некуда; свободный встал бы на своё место
        # перешли на предложенный — пинг прежний: от него зависит ширина строки
        known = was.other and was.other[1].id == srv.id
        return replace(was, left=True, other=was.other if known else (ctrl.pings.ms.get(srv.id, False), srv))

    def _down(self, g: Group) -> bool:
        health = self._win.ctrl.health
        return health.state(g.working) == Health.DOWN and g in health.groups(g.working)

    def forget(self) -> None:
        """Сообщение закрылось: вернуться уже нельзя, остаются только неотвечающие сейчас."""
        self._rows = [x for x in self._rows if not x.left and self._down(x.group)]

    def model(self) -> slint.ListModel:
        """[DownView] (down.slint)."""
        more = len(self._rows) - _ROWS
        return ui.model([{"cards": [x.card for x in self._rows[:_ROWS]], "down": sum(not x.left for x in self._rows),
                          "more": T.groups.more.format(n=more) if more > 0 else ""}] if self._rows else [])

    def switch(self, group_id: str) -> bool:
        """Кнопка строки: перевести группу на замену или вернуть неотвечающий сервер; False — строки или замены нет."""
        groups = self._win.ctrl.groups
        match next((x for x in self._rows if x.group.id == group_id), None):
            case _DownGroup(server=server, left=True):
                groups.put_back(group_id, server)
            case _DownGroup(other=(_, server)):
                groups.pick(group_id, server.id)
            case _:
                return False
        self._win.show_group(group_id)
        return True

    def left_from(self, group_id: str, server_id: str) -> bool:
        return any(x.left and (x.group.id, x.server.id) == (group_id, server_id) for x in self._rows)


class _Toast:
    """Тост окна программы: время показа — как у обычного тоста, считает его окно."""

    def __init__(self, win: MainWindow) -> None:
        self._win = win
        self.shown = False

    def show(self, views: slint.ListModel) -> None:
        """Показать вместо прежнего тоста; уже показан — отсчёт времени заново."""
        self.shown = False   # иначе clear_toast закончил бы это сообщение
        self._win.toast("")
        self.shown = True
        self.draw(views)

    def draw(self, views: slint.ListModel) -> None:
        self._win.ui.Status.down = views

    def hide(self) -> None:
        if self.shown:
            self.shown = False
            self.draw(ui.model([]))


class _Notice:
    """Окно-уведомление: одно на программу, все группы сообщения — в нём. on_act(id группы) — кнопка строки: меняет
    сервер, не открывая главное окно; on_open(id группы) — «Открыть»; on_end — закрылось само или крестиком."""

    def __init__(self, win: MainWindow, module: ModuleType, on_act: Callable[[str], None],
                 on_open: Callable[[str], None], on_end: Callable[[], None]) -> None:
        self._win, self._module = win, module
        self._on_act, self._on_open, self._on_end = on_act, on_open, on_end
        self._ui = None   # окно создаётся при первом показе
        self._popup = winpopup.Popup()
        self._timer = slint.Timer()
        self.shown = False

    def show(self, views: slint.ListModel) -> None:
        """Показать или обновить; отсчёт времени — заново."""
        self.draw(views)
        self._timer.start(slint.TimerMode.SingleShot, _SHOWN, self._on_timeout)
        if not self.shown:
            self.shown = True
            self._popup.watch(self._ui.tall)
            self._ui.show()

    def draw(self, views: slint.ListModel) -> None:
        if not self._ui:
            self._ui = self._module.DownNotice()
            self._ui.framed = not winpopup.ROUNDED
            self._win.bind(self._ui, act=self._on_act, open=self._on_open, dismiss=self._on_dismiss)
        ui.retranslate(self._ui)
        self._ui.views = views

    def hide(self) -> None:
        """Главное окно скрыто — цикл событий завершается, MainWindow.run запускает его снова."""
        if self.shown:
            self.shown = False
            self._timer.stop()
            self._popup.unwatch()
            self._ui.hide()

    def _on_timeout(self) -> None:
        if self._popup.hovered():
            self._timer.start(slint.TimerMode.SingleShot, _LINGER, self._on_timeout)
        else:
            self._on_dismiss()

    def _on_dismiss(self) -> None:
        self.hide()
        self._on_end()


class DownAlerts:
    """Где сообщить о неотвечающих группах: пользователь в окне программы — тост, в другой программе — уведомление.
    Настройка «Уведомлять, если сервер не отвечает» (notify_down) выключает и то и другое."""

    def __init__(self, win: MainWindow, module: ModuleType) -> None:
        self._win = win
        self._groups = _DownGroups(win)
        self._toast = _Toast(win)
        self._notice = _Notice(win, module, self._on_act, self.open, self._on_end)
        self._held = False    # экран занят: сообщить, когда освободится
        self._front = False   # окно впереди других программ
        self._remind = False  # пользователь перешёл в окно: напомнить
        win.bind(win.ui.Status, down_act=self._on_act, down_open=self._on_open,
                 down_close=self._on_close)

    def tell(self) -> None:
        """Рабочий сервер групп перестал отвечать. Экран занят (игра, видео, блокировка) — уведомление ждёт."""
        front = self._in_front()
        self._held = not front and winpopup.busy()
        if not self._held:
            self._show(self._toast if front else self._notice)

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
            self._show(self._toast)

    def open(self, group_id: str) -> None:
        """Окно программы с этой группой и тостом."""
        self._win.bring_up()
        self._win.show_group(group_id)
        self._show(self._toast)

    def refresh(self) -> None:
        """Группы изменились: показанное сообщение — обновить. Не показано, а с неотвечающего сервера ушли в окне
        программы — тост с «Вернуть»."""
        changed = self._groups.update()
        if self._shown:
            if changed:
                self._draw()
        elif self._groups.left and self._in_front():
            self._show(self._toast)
        self._on_end()

    def offers_back(self, group_id: str, server_id: str) -> bool:
        """С неотвечающего сервера группы только что ушли, и «Вернуть» уже есть в сообщении о нём."""
        self.refresh()
        return self._toast.shown and self._groups.left_from(group_id, server_id)

    def hide_notice(self) -> None:
        self._notice.hide()

    def clear_toast(self) -> None:
        if self._toast.shown:
            self._toast.hide()
            self._on_end()

    @property
    def _shown(self) -> list[_Toast | _Notice]:
        return [x for x in (self._toast, self._notice) if x.shown]

    def _in_front(self) -> bool:
        return self._win.visible and winapi.in_front()

    def _show(self, where: _Toast | _Notice) -> None:
        """Сообщить, если есть о ком."""
        if self._win.ctrl.store.settings.notify_down:
            self._groups.update()
            self._draw(where)

    def _draw(self, *anew: _Toast | _Notice) -> None:
        """Показанное — по нынешним группам, их нет — скрыть; anew — показать, отсчёт времени — заново."""
        for x in (self._toast, self._notice):
            if not self._groups:
                x.hide()
            elif x in anew:
                x.show(self._groups.model())
            elif x.shown:
                x.draw(self._groups.model())

    def _on_end(self) -> None:
        if not self._shown:
            self._groups.forget()

    def _on_act(self, group_id: str) -> None:
        """Кнопка строки. Отсчёт — заново: есть время передумать."""
        if self._groups.switch(group_id):
            self._groups.update()
            self._draw(*self._shown)

    def _on_open(self, group_id: str) -> None:
        """Щелчок по строке тоста мимо кнопки."""
        self._win.show_group(group_id)

    def _on_close(self) -> None:
        """Крестик тоста."""
        self.clear_toast()
