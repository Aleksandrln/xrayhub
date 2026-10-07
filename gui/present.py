"""Состояние контроллера → текст и цвет для виджетов."""
from __future__ import annotations

from pathlib import PurePath, PureWindowsPath

from app.controller import Controller
from app.services.conns import match_rule
from app.services.tun import protected
from app.state.models import GROUP, OTHERS, Group, Rule
from app.state.catalog import MANUAL
from engine.core import State
from engine.singconf import BLOCK, DIRECT
from .kit.texts import T
from .kit.theme import GREEN, GREY, RED, YELLOW, fmt_bytes, fmt_uptime, ping_text, plural, split_flag

CORES = "cores"  # conn_rule: соединение ядра XrayHub (первое правило sing-box — ядра напрямую)

# Тон состояния ядра и sing-box; остальные — GREY.
_STATE_TONE = {State.RUNNING: GREEN, State.STARTING: YELLOW, State.RESTARTING: YELLOW, State.FAILED: RED}


def group_status(ctrl: Controller, g: Group) -> tuple[str, str]:
    """Состояние порта группы."""
    if not g.refs:
        return T.status.empty, GREY
    if not g.port:
        return T.status.no_port, GREY
    if not g.enabled:
        return T.status.off, GREY
    if g.port in ctrl.ports.errors:
        return ctrl.ports.errors[g.port], RED
    if not ctrl.store.catalog.resolve(g):
        return T.status.server_missing, RED
    st = ctrl.ports.status.state
    if st == State.RUNNING:
        return (T.status.running, GREEN) if g.port in ctrl.ports.core.active else (T.status.applying, YELLOW)
    if st in (State.STARTING, State.RESTARTING):
        return T.status.starting, YELLOW
    if st == State.FAILED:
        return T.status.failed, RED
    return T.status.waiting, YELLOW


def group_title(g: Group) -> str:
    """Имя группы без эмодзи: у автогруппы это имя сервера."""
    return split_flag(g.name)[1] or g.name


def ago(sec: float) -> str:
    """Сколько прошло: «5 мин назад»."""
    if sec < 60:
        return T.ago.now
    if sec < 3600:
        return T.ago.minutes.format(n=int(sec // 60))
    if sec < 86400:
        return T.ago.hours.format(n=int(sec // 3600))
    return T.ago.days.format(n=int(sec // 86400))


def apps_text(n: int) -> str:
    """«1 приложение», «3 приложения», «5 приложений»."""
    return plural(n, T.groups.apps_one, T.groups.apps_few, T.groups.apps_many).format(n=n)


def source_title(ctrl: Controller, sub_id: str) -> str:
    """Название подписки или «Добавленные вручную»."""
    if sub_id == MANUAL:
        return T.subs.manual
    sub = ctrl.store.catalog.subscription(sub_id)
    return sub.name if sub else ""


def core_status(ctrl: Controller, sys_stats: dict, version: str) -> tuple[str, str]:
    """Первая строка — состояние; ниже — версия или причина сбоя."""
    st, detail = ctrl.ports.status.state, ctrl.ports.status.detail
    color = _STATE_TONE.get(st, GREY)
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
    color = _STATE_TONE.get(st, GREY)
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
    text = T.rule_dialog.auto_choice if g.auto else T.rule_dialog.group_choice
    return text.format(group=group_title(g), port=g.port or T.groups.no_port)


def rule_title(rule: Rule) -> str:
    """Имя правила или имена его exe."""
    if rule.id == OTHERS:
        return T.rules.others
    return rule.name or ", ".join(exe_name(p) for p in rule.processes) or T.rules.unnamed


def exe_name(path: str) -> str:
    return (PureWindowsPath(path) if "\\" in path else PurePath(path)).name if path else ""


def core_names(ctrl: Controller) -> set[str]:
    """Имена exe ядер в нижнем регистре: для conn_rule."""
    return {n.lower() for n in protected(ctrl.store.settings)}


def conn_rule(ctrl: Controller, c: dict, cores: set[str]) -> str:
    """id правила XrayHub, по которому sing-box отправил соединение (Clash API): OTHERS — ни одно не подошло,
    CORES — ядро XrayHub (cores — core_names), "" — не найдено (правила изменились после соединения)."""
    if c.get("rule") == "final":
        return OTHERS
    meta = c.get("metadata") or {}
    if exe_name(meta.get("processPath", "")).lower() in cores:
        return CORES
    r = match_rule(ctrl.store.rules, meta)
    return r.id if r else ""


def conn_out(ctrl: Controller, c: dict) -> str:
    """Выход соединения: группа порта, «Напрямую» или порт, если группы с ним нет."""
    tag = (c.get("chains") or [""])[0]
    if tag == DIRECT:
        return T.rules.direct
    if tag.startswith("port-") and tag[5:].isdigit():
        port = int(tag[5:])
        g = next((g for g in ctrl.store.groups if g.port == port), None)
        return group_title(g) if g else T.conns.port.format(port=port)
    return tag


def rule_speeds(ctrl: Controller) -> dict[str, float]:
    """id правила → скорость загрузки его соединений (conn_rule). Вызывается в GUI-потоке на каждый опрос."""
    out: dict[str, float] = {}
    cores = core_names(ctrl)
    for c in ctrl.conns.items:
        if not (speed := ctrl.conns.speeds.get(c.get("id", ""))):
            continue
        if (rule_id := conn_rule(ctrl, c, cores)) not in ("", CORES):
            out[rule_id] = out.get(rule_id, 0) + speed.down
    return out


def rule_target(ctrl: Controller, rule: Rule) -> dict:
    """Куда правило отправляет трафик: target — группа, сервер автогруппы или действие; detail — сервер, пинг
    и порт или почему порт не работает и что вместо него (запасное действие); cc — флаг сервера автогруппы."""
    out = {"target": action_name(rule.action), "detail": "", "detail_tone": GREY, "auto": False, "cc": "",
           "dot_tone": RED if rule.action == BLOCK else GREY}
    if rule.action != GROUP:
        return out
    fallback = action_name(ctrl.store.settings.on_port_down)
    g = ctrl.store.groups.get(rule.group_id)
    if not g:
        return out | {"target": T.rules.group_gone, "detail": T.rules.fallback.format(action=fallback),
                      "detail_tone": RED}
    srv = ctrl.store.catalog.resolve(g)
    cc, name = split_flag(srv.name) if srv else ("", "")
    if g.auto:
        out |= {"target": name or group_title(g), "auto": True, "cc": cc}
    else:
        out["target"] = group_title(g)
    if ctrl.ports.group_up(g):
        ping = ping_text(ctrl.pings.ms.get(srv.id, False))[0] if srv else ""
        first = source_title(ctrl, srv.source) if g.auto and srv else name
        detail = " · ".join(x for x in (first, ping, f":{g.port}") if x)
        return out | {"detail": detail, "dot_tone": GREEN}
    status, tone = group_status(ctrl, g)
    return out | {"detail": T.rules.down_state.format(status=status, action=fallback), "detail_tone": YELLOW,
                  "dot_tone": GREY if tone == GREY else tone}
