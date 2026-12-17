"""Состояние контроллера → текст и цвет для виджетов."""
from __future__ import annotations

from pathlib import PurePath, PureWindowsPath

from app.controller import Controller
from app.services.children import BY_NAME, INHERITED, Origin
from app.state.models import GROUP, OTHERS, Group, Rule
from app.state.catalog import MANUAL
from engine.routing.plan import BLOCK, DIRECT
from engine.status import State
from common.texts import T, plural
from .kit.theme import GREEN, GREY, RED, YELLOW, fmt_bytes, fmt_uptime, ping_text, split_flag

CORES = "cores"  # conn_rule: соединение ядра XrayHub (первое правило sing-box — ядра в общий direct)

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
    if error := ctrl.ports.error(g.port):
        return error, RED
    if not ctrl.store.catalog.resolve(g):
        return T.status.server_missing, RED
    st = ctrl.ports.status.state
    if st == State.RUNNING:
        return (T.status.running, GREEN) if ctrl.ports.group_up(g) else (T.status.applying, YELLOW)
    if st in (State.STARTING, State.RESTARTING):
        return T.status.starting, YELLOW
    if st == State.FAILED:
        return T.status.failed, RED
    return T.status.waiting, YELLOW


def group_title(g: Group) -> str:
    """Имя группы без эмодзи (у группы, созданной по серверу, это имя сервера)."""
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


def core_status(ctrl: Controller, sys_stats: dict) -> tuple[str, str]:
    """Первая строка — состояние; ниже — версия (из вывода работающего xray) или причина сбоя."""
    st, detail = ctrl.ports.status.state, ctrl.ports.status.detail
    color = _STATE_TONE.get(st, GREY)
    text = {State.RUNNING: T.core.running, State.STARTING: T.core.starting, State.RESTARTING: T.core.restarting,
            State.FAILED: T.core.failed, State.STOPPED: T.core.stopped}[st]
    if st == State.RUNNING and sys_stats:
        mem = sys_stats.get("Sys") or sys_stats.get("Alloc") or 0
        text += f" · {fmt_bytes(mem)} · {fmt_uptime(int(sys_stats.get('Uptime', 0)))}"
    if (version := ctrl.ports.core.version) and st == State.RUNNING:
        text += "\n" + version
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


def exe_name(path: str) -> str:
    return (PureWindowsPath(path) if "\\" in path else PurePath(path)).name if path else ""


def host_text(domain: str) -> str:
    """Суффикс домена правила как в диалоге: «.example.com» (только поддомены) — «*.example.com»."""
    return f"*{domain}" if domain.startswith(".") else domain


def rule_conditions(rule: Rule) -> str:
    """Хосты, IP и порты правила адресов и сетей через запятую."""
    return ", ".join([host_text(d) for d in rule.domains] + rule.ip_cidr + [str(p) for p in rule.ports])


def rule_title(rule: Rule) -> str:
    """Имя правила, имена его exe или условия."""
    if rule.id == OTHERS:
        return T.rules.others
    return rule.name or ", ".join(exe_name(p) for p in rule.processes) or rule_conditions(rule) or T.rules.unnamed


def conn_rule(ctrl: Controller, c: dict) -> str:
    """id правила XrayHub соединения (Clash API) — по selector слота правила в chains (Routing.rule_of);
    CORES — ядра XrayHub (их правило — общий direct без selector)."""
    chains = c.get("chains") or []
    return CORES if chains == [DIRECT] else ctrl.routing.rule_of(chains)


def conn_rule_title(rule_id: str, rule: Rule | None) -> str:
    """Правило соединения в таблице: ядра XrayHub, «—» без правила."""
    if rule_id == CORES:
        return T.conns.cores_rule
    return rule_title(rule) if rule else "—"


def conn_rule_mark(title: str, kind: str) -> str:
    """Название правила с пометкой Origin.kind: потомок или совпадение по имени exe."""
    if kind == INHERITED:
        return T.conns.inherited.format(rule=title)
    return T.conns.by_name.format(rule=title) if kind == BY_NAME else title


def conn_origin(ctrl: Controller, origin: Origin, app: str) -> str:
    """Строка «Наследование» в «Сведениях» соединения процесса app (имя exe); не унаследован — пусто."""
    if origin.kind == INHERITED:
        return T.conn_info.inherited
    if origin.kind != BY_NAME:
        return ""
    if parent := ctrl.store.rules.get(origin.by_parent):
        return T.conn_info.by_name_rule.format(app=app, rule=rule_title(parent))
    return T.conn_info.by_name.format(app=app)


def conn_launched(ctrl: Controller, origin: Origin, parent: str) -> str:
    """Рядом с хостом соединения, попавшего в правило по имени: кто запустил процесс — правило родителя
    (Origin.by_parent) или exe родителя; иначе пусто."""
    if origin.kind != BY_NAME:
        return ""
    by_parent = ctrl.store.rules.get(origin.by_parent)
    who = rule_title(by_parent) if by_parent else parent
    return T.conns.launched.format(app=who) if who else ""


def conn_out(ctrl: Controller, rule_id: str) -> str:
    """Выход соединения правила rule_id — текущая цель правила: группа порта, «Напрямую» или порт, если группы
    с ним нет. Соединение, открытое до смены цели, остаётся на прежней."""
    target = DIRECT if rule_id == CORES else ctrl.routing.targets.get(rule_id)
    if target == DIRECT:
        return T.rules.direct
    if isinstance(target, int):
        g = next((g for g in ctrl.store.groups if g.port == target), None)
        return group_title(g) if g else T.conns.port.format(port=target)
    return ""


def rule_speeds(ctrl: Controller) -> dict[str, float]:
    """id правила → скорость загрузки его соединений (conn_rule). Вызывается в GUI-потоке на каждый опрос."""
    out: dict[str, float] = {}
    for c in ctrl.conns.items:
        if not (speed := ctrl.conns.speeds.get(c.get("id", ""))):
            continue
        if (rule_id := conn_rule(ctrl, c)) not in ("", CORES):
            out[rule_id] = out.get(rule_id, 0) + speed.down
    return out


def off_fate(ctrl: Controller) -> str:
    """Куда идёт трафик выключенного правила (выключенной группы): как у «Все остальные» — их группа, если она
    работает, иначе их действие или on_port_down (Routing._target)."""
    s = ctrl.store
    o = s.rules.others
    g = s.groups.get(o.group_id) if o.action == GROUP else None
    if g and ctrl.ports.group_up(g):
        return T.groups.off_group.format(group=group_title(g))
    return T.groups.off_block if (o.action if o.action != GROUP else s.settings.on_port_down) == BLOCK \
        else T.groups.off_direct


def rule_target(ctrl: Controller, rule: Rule) -> dict:
    """Куда правило отправляет трафик: target — группа или действие; detail — сервер, пинг и порт или почему порт
    не работает и что вместо него: у выключенной группы — как у «Все остальные» (off_fate), иначе запасное
    действие."""
    out = {"target": action_name(rule.action), "detail": "", "detail_tone": GREY, "dot_tone": GREY}
    if rule.action != GROUP:
        return out
    fallback = action_name(ctrl.store.settings.on_port_down)
    g = ctrl.store.groups.get(rule.group_id)
    if not g:
        return out | {"target": T.rules.group_gone, "detail": T.rules.fallback.format(action=fallback),
                      "detail_tone": RED, "dot_tone": RED}
    srv = ctrl.store.catalog.resolve(g)
    out["target"] = group_title(g)
    if ctrl.ports.group_up(g):
        ping = ping_text(ctrl.pings.ms.get(srv.id, False))[0] if srv else ""
        name = split_flag(srv.name)[1] if srv else ""
        detail = " · ".join(x for x in (name, ping, f":{g.port}") if x)
        return out | {"detail": detail, "dot_tone": GREEN}
    status, tone = group_status(ctrl, g)
    action = fallback if g.enabled or rule.id == OTHERS else off_fate(ctrl)
    return out | {"detail": T.rules.down_state.format(status=status, action=action), "detail_tone": tone,
                  "dot_tone": tone}
