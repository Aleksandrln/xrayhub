"""Состояние контроллера → текст и цвет для виджетов."""
from __future__ import annotations

from app.controller import Controller
from app.models import GROUP, Group, Rule
from app.store import MANUAL
from engine.core import State
from engine.singconf import BLOCK
from .kit.texts import T
from .kit.theme import GREEN, GREY, MUTED, RED, TEXT, YELLOW, fmt_bytes, fmt_uptime, plain


def group_status(ctrl: Controller, g: Group) -> tuple[str, str]:
    """Состояние порта группы."""
    if not g.port:
        return T.status.no_port, GREY
    if not g.enabled:
        return T.status.off, GREY
    if g.port in ctrl.ports.errors:
        return ctrl.ports.errors[g.port], RED
    if not ctrl.store.resolve(g):
        return T.status.server_missing, RED
    st = ctrl.ports.status.state
    if st == State.RUNNING:
        return (T.status.running, GREEN) if g.port in ctrl.ports.core.active else (T.status.applying, YELLOW)
    if st in (State.STARTING, State.RESTARTING):
        return T.status.starting, YELLOW
    if st == State.FAILED:
        return T.status.failed, RED
    return T.status.waiting, YELLOW


def source_title(ctrl: Controller, sub_id: str) -> str:
    """Название подписки или «Добавленные вручную»."""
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


def group_choice(g: Group) -> str:
    """Группа в списке действий правила."""
    return T.rule_dialog.group_choice.format(group=plain(g.name), port=g.port or T.groups.no_port)


def rule_action(ctrl: Controller, rule: Rule) -> tuple[str, str]:
    """Действие правила и куда трафик идёт сейчас (порт группы не работает — запасное действие)."""
    if rule.action != GROUP:
        return action_name(rule.action), RED if rule.action == BLOCK else TEXT
    fallback = action_name(rule.on_port_down)
    g = ctrl.store.group(rule.group_id)
    if not g:
        return T.rules.group_gone.format(fallback=fallback), RED
    if not g.port:
        return T.rules.group_no_port.format(group=plain(g.name), fallback=fallback), YELLOW
    if not ctrl.group_up(g):
        return T.rules.group_down.format(group=plain(g.name), port=g.port, fallback=fallback), YELLOW
    return T.rules.to_group.format(group=plain(g.name), port=g.port), GREEN if rule.enabled else MUTED
