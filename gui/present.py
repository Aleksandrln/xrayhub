"""Состояние контроллера → текст и цвет для виджетов."""
from __future__ import annotations

from app.controller import Controller
from app.models import PORT, Binding, Rule
from app.store import MANUAL
from engine.core import State
from engine.singconf import BLOCK
from .kit.texts import T
from .kit.theme import GREEN, GREY, MUTED, RED, TEXT, YELLOW, fmt_bytes, fmt_uptime, plain


def binding_status(ctrl: Controller, b: Binding) -> tuple[str, str]:
    if not b.enabled:
        return T.status.off, GREY
    if b.port in ctrl.ports.errors:
        return ctrl.ports.errors[b.port], RED
    if not ctrl.store.resolve(b):
        return T.status.server_missing, RED
    st = ctrl.ports.status.state
    if st == State.RUNNING:
        return (T.status.running, GREEN) if b.port in ctrl.ports.core.active else (T.status.applying, YELLOW)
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
    st, detail = ctrl.ports.status.state, ctrl.ports.status.detail
    color = {State.RUNNING: GREEN, State.STARTING: YELLOW, State.RESTARTING: YELLOW, State.FAILED: RED}.get(st, GREY)
    text = {State.RUNNING: T.core.running, State.STARTING: T.core.starting, State.RESTARTING: T.core.restarting,
            State.FAILED: T.core.failed, State.STOPPED: T.core.stopped}[st]
    if st == State.RUNNING and sys_stats:
        mem = sys_stats.get("Sys") or sys_stats.get("Alloc") or 0
        text += f" · {fmt_bytes(mem)} · {fmt_uptime(int(sys_stats.get('Uptime', 0)))}"
    if version and st == State.RUNNING:
        text += "\n" + " ".join(version.split()[:2])  # «Xray 26.3.27»
    if st == State.FAILED and detail:
        text += "\n" + detail.splitlines()[0][:120]
    return text, color


def tun_status(ctrl: Controller) -> tuple[str, str]:
    """Состояние sing-box; при ошибке — вторая строка с причиной."""
    st = ctrl.tun.status.state
    color = {State.RUNNING: GREEN, State.STARTING: YELLOW, State.RESTARTING: YELLOW, State.FAILED: RED}.get(st, GREY)
    text = {State.RUNNING: T.tun.running, State.STARTING: T.tun.starting, State.RESTARTING: T.tun.restarting,
            State.FAILED: T.tun.failed, State.STOPPED: T.tun.stopped}[st]
    if st == State.FAILED and (lines := ctrl.tun.status.detail.strip().splitlines()):
        # первая строка — что случилось, последняя — вывод sing-box с причиной
        text += "".join("\n" + line[:120] for line in dict.fromkeys((lines[0], lines[-1])))
    return text, color


def action_name(action: str) -> str:
    return T.rules.block if action == BLOCK else T.rules.direct


def port_choice(ctrl: Controller, b: Binding) -> str:
    """Порт в списке действий правила."""
    return T.rule_dialog.port_choice.format(port=b.port, server=plain(b.server_name) or group_title(ctrl, b.sub_id))


def rule_action(ctrl: Controller, rule: Rule) -> tuple[str, str]:
    """Действие правила и куда трафик идёт сейчас (порт остановлен — запасное действие)."""
    if rule.action != PORT:
        return action_name(rule.action), RED if rule.action == BLOCK else TEXT
    fallback = action_name(rule.on_port_down)
    b = ctrl.store.binding(rule.port_id)
    if not b:
        return T.rules.port_gone.format(fallback=fallback), RED
    if not ctrl.port_up(b.id):
        return T.rules.port_down.format(port=b.port, fallback=fallback), YELLOW
    return T.rules.to_port.format(port=b.port), GREEN if rule.enabled else MUTED
