"""Владелец панели «Порты» (макет gui/layout/ports.py) и подписчик событий порта: меню порта открывается
и с карточки, и с чипа в «Подписках»."""
from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING

from app.controller import Controller
from app.models import Binding
from gui.kit.theme import fmt_speed, split_flag
from gui.present import TONES, binding_status, group_title

if TYPE_CHECKING:
    from .window import MainWindow


def binding_item(ctrl: Controller, b: Binding) -> SimpleNamespace:
    """Элемент привязки: карточка порта, чип, меню порта (events.Port)."""
    status, color = binding_status(ctrl, b)
    return SimpleNamespace(id=b.id, port=b.port, enabled=b.enabled, tone=TONES[color], status=status,
                           socks=f"socks5://127.0.0.1:{b.port}", http=f"http://127.0.0.1:{b.port}")


class PortsPanel:
    def __init__(self, win: MainWindow) -> None:
        self._win = win

    def get_ports(self) -> SimpleNamespace:
        ctrl = self._win.ctrl
        core, core_tone = self._win.core_status()
        bindings = sorted(ctrl.store.bindings, key=lambda x: x.port)
        return SimpleNamespace(bindings=[self._card_item(b) for b in bindings], core=core, core_tone=core_tone)

    def _card_item(self, b: Binding) -> SimpleNamespace:
        ctrl = self._win.ctrl
        srv = ctrl.store.resolve(b)
        cc, name = split_flag(srv.name) if srv else ("", b.server_name)
        st = ctrl.ports.stats.get(b.port)
        item = binding_item(ctrl, b)
        running = item.tone == "ok" and st
        return SimpleNamespace(
            **vars(item), listen=ctrl.store.settings.listen, server_id=b.server_id, cc=cc, name=name,
            missing=srv is None, group=group_title(ctrl, b.sub_id),
            up=fmt_speed(st["up"]) if running else "", down=fmt_speed(st["down"]) if running else "",
            ping=ctrl.pings.ms.get(srv.id, False) if srv else False)

    # --- колбэки ---

    def on_start_all(self) -> None:
        self._win.ctrl.set_all(True)

    def on_stop_all(self) -> None:
        self._win.ctrl.set_all(False)

    def on_restart_core(self) -> None:
        self._win.ctrl.restart_core()

    def on_ping(self, b: SimpleNamespace) -> None:
        self._win.ctrl.ping_binding(b.id)

    # --- подписки: events.Port, states.PortForm ---

    def on_port_toggle(self, b: SimpleNamespace, on: bool | None = None) -> None:
        """Из меню — переключить, с Toggle — новое значение."""
        self._win.ctrl.set_enabled(b.id, not b.enabled if on is None else on)

    def on_port_remove(self, b: SimpleNamespace) -> None:
        self._win.ctrl.remove_binding(b.id)

    def on_port_form_change(self, port: int, b: SimpleNamespace) -> str:
        """Текст ошибки (порт занят) показывается в диалоге."""
        return self._win.ctrl.set_port(b.id, port)
