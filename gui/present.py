"""Состояние контроллера → текст и цвет для виджетов."""
from __future__ import annotations

from app.controller import Controller
from app.models import Binding
from app.store import MANUAL
from engine.core import State
from .kit.texts import T
from .kit.theme import GREEN, GREY, RED, YELLOW, fmt_bytes, fmt_uptime


def binding_status(ctrl: Controller, b: Binding) -> tuple[str, str]:
    if not b.enabled:
        return T.status.off, GREY
    if b.port in ctrl.port_errors:
        return ctrl.port_errors[b.port], RED
    if not ctrl.store.resolve(b):
        return T.status.server_missing, RED
    st = ctrl.core_state
    if st == State.RUNNING:
        return (T.status.running, GREEN) if b.port in ctrl.core.active else (T.status.applying, YELLOW)
    if st in (State.STARTING, State.RESTARTING):
        return T.status.starting, YELLOW
    if st == State.FAILED:
        return T.status.failed, RED
    return T.status.waiting, YELLOW


def group_title(ctrl: Controller, sub_id: str) -> str:
    if sub_id == MANUAL:
        return T.subs.manual
    sub = ctrl.store.subscription(sub_id)
    return sub.name if sub else ""


def core_status(ctrl: Controller, sys_stats: dict, version: str) -> tuple[str, str]:
    """Первая строка — состояние; ниже — версия или причина сбоя."""
    st = ctrl.core_state
    color = {State.RUNNING: GREEN, State.STARTING: YELLOW, State.RESTARTING: YELLOW, State.FAILED: RED}.get(st, GREY)
    text = {State.RUNNING: T.core.running, State.STARTING: T.core.starting, State.RESTARTING: T.core.restarting,
            State.FAILED: T.core.failed, State.STOPPED: T.core.stopped}[st]
    if st == State.RUNNING and sys_stats:
        mem = sys_stats.get("Sys") or sys_stats.get("Alloc") or 0
        text += f" · {fmt_bytes(mem)} · {fmt_uptime(int(sys_stats.get('Uptime', 0)))}"
    if version and st == State.RUNNING:
        text += "\n" + " ".join(version.split()[:2])  # «Xray 26.3.27»
    if st == State.FAILED and ctrl.core_detail:
        text += "\n" + ctrl.core_detail.splitlines()[0][:120]
    return text, color
