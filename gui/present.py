"""Состояние контроллера → текст и цвет для виджетов."""
from __future__ import annotations

import functools
import time

from app.controller import Controller
from app.services.conns import Conn
from app.services.health import Health
from app.state.models import GROUP, OTHERS, Group, Rule, SubInfo
from app.state.catalog import MANUAL
from app.state.rules import is_folder, pure_path
from engine.routing.plan import BLOCK
from engine.status import State
from common.texts import T, plural
from .kit.theme import GREEN, GREY, MUTED, RED, YELLOW, fmt_bytes, fmt_pair, fmt_uptime, ping_text, split_flag

CORES = "cores"  # conn_rule: соединение ядра XrayHub (роутер всегда ведёт их напрямую)

# Подписка заканчивается: осталось меньше доли трафика или времени, с.
_LOW_TRAFFIC, _LOW_TIME = 0.1, 3 * 86400

_REASON_MAX = 120  # символов в строке причины сбоя sing-box

# Тон состояния ядра и sing-box; остальные — GREY.
_STATE_TONE = {State.RUNNING: GREEN, State.STARTING: YELLOW, State.RESTARTING: YELLOW, State.FAILED: RED}


def no_answer(ctrl: Controller, g: Group) -> tuple[str, str] | None:
    """Рабочий сервер группы не отвечает: текст и тон; None — отвечает или ещё не проверен."""
    return {Health.CHECKING: None, Health.OK: None, Health.DOWN: (T.status.no_answer, RED),
            Health.OFFLINE: (T.status.offline, YELLOW)}[ctrl.health.state(g.working)]


def switch_status(ctrl: Controller, g: Group) -> tuple[str, str]:
    """Включена ли группа: GREEN — её сервер в ядре, порт открыт и трафик идёт через него, хотя бы сервер и не
    отвечал."""
    if not g.refs:
        return T.status.empty, GREY
    if not g.enabled:
        return T.status.off, GREY
    if error := ctrl.ports.error(g):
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


def group_status(ctrl: Controller, g: Group) -> tuple[str, str]:
    """Состояние группы и её порта; у включённой — и её сервера. Он ещё проверяется — «работает»: трафик уже идёт
    через него."""
    status = switch_status(ctrl, g)
    return status[1] == GREEN and no_answer(ctrl, g) or status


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


def sub_usage(info: SubInfo) -> tuple[str, str]:
    """Трафик и срок подписки: «42 из 100 ГБ · до 15.01.2027»; панель не сообщила — пусто. Тон: заканчивается —
    YELLOW, закончилось — RED."""
    parts, tones = [], {MUTED}
    if info.total:
        used, total, unit = fmt_pair(info.used, info.total)
        parts.append(T.section.traffic.format(used=used.removesuffix(".0"), total=total.removesuffix(".0"), unit=unit))
        left = info.total - info.used
        tones.add(RED if left <= 0 else YELLOW if left < info.total * _LOW_TRAFFIC else MUTED)
    if info.expire:
        left = info.expire - time.time()
        date = time.strftime(T.units.date, time.localtime(info.expire))
        parts.append((T.section.until if left > 0 else T.section.expired).format(date=date))
        tones.add(RED if left <= 0 else YELLOW if left < _LOW_TIME else MUTED)
    return " · ".join(parts), next(t for t in (RED, YELLOW, MUTED) if t in tones)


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


def tun_status(ctrl: Controller) -> tuple[str, str, str]:
    """Состояние роутера sing-box, тон и подсказка. При ошибке в тексте — пауза до повтора и причина коротко,
    в подсказке — причина целиком."""
    status = ctrl.tun.status
    st = status.state
    color = _STATE_TONE.get(st, GREY)
    text = {State.RUNNING: T.tun.running, State.STARTING: T.tun.starting, State.RESTARTING: T.tun.restarting,
            State.FAILED: T.tun.failed, State.STOPPED: T.tun.stopped}[st]
    if st != State.FAILED:
        return text, color, ""
    if status.retry:
        text = T.tun.failed_retry.format(sec=status.retry)
    reason = (line if len(line) <= _REASON_MAX else line[:_REASON_MAX] + "…" for line in status.reason)
    return "\n".join((text, *reason)), color, status.detail.strip()


def action_name(action: str) -> str:
    return T.rules.block if action == BLOCK else T.rules.direct


@functools.lru_cache(4096)
def exe_name(path: str) -> str:
    """Имя exe; у папки правила — её имя с разделителем на конце («Games\\»), у корня диска — весь путь."""
    name = pure_path(path).name
    return (name + path[-1] if name else path) if is_folder(path) else name


def host_text(domain: str) -> str:
    """Суффикс домена правила как в диалоге: «.example.com» (только поддомены) — «*.example.com»."""
    return f"*{domain}" if domain.startswith(".") else domain


def rule_conditions(rule: Rule) -> str:
    """Хосты, IP и порты правила адресов и сетей через запятую."""
    return ", ".join([host_text(d) for d in rule.domains] + rule.ip_cidr + [str(p) for p in rule.ports])


def rule_title(rule: Rule) -> str:
    """Имя правила, имена его exe и папок или условия."""
    if rule.id == OTHERS:
        return T.rules.others
    return rule.name or ", ".join(exe_name(p) for p in rule.processes) or rule_conditions(rule) or T.rules.unnamed


def conn_rule(c: Conn) -> str:
    """id правила XrayHub соединения; CORES — ядра XrayHub."""
    return CORES if c.reason == "protect" else c.rule


def conn_out(ctrl: Controller, c: Conn) -> str:
    """Куда идёт соединение: группа или действие; "" — группы уже нет."""
    if not c.group:
        return action_name(c.action)
    g = ctrl.store.groups.get(c.group)
    return group_title(g) if g else ""


def rule_speeds(ctrl: Controller) -> dict[str, float]:
    """id правила → скорость загрузки его соединений (conn_rule). Вызывается в GUI-потоке на каждый опрос."""
    out: dict[str, float] = {}
    for c in ctrl.conns.items:
        if not (speed := ctrl.conns.speeds.get(c.id)):
            continue
        if (rule_id := conn_rule(c)) not in ("", CORES):
            out[rule_id] = out.get(rule_id, 0) + speed.down
    return out


def off_fate(ctrl: Controller) -> str:
    """Куда идёт трафик выключенного правила (выключенной группы): как у «Все остальные» — их группа, если она
    работает, иначе их действие или on_port_down (Routing._target). Потомок программы другого правила идёт по нему,
    но заранее это неизвестно."""
    s = ctrl.store
    o = s.rules.others
    g = s.groups.get(o.group_id) if o.action == GROUP else None
    if g and ctrl.ports.route_up(g):
        return T.groups.off_group.format(group=group_title(g))
    return T.groups.off_block if (o.action if o.action != GROUP else s.settings.on_port_down) == BLOCK \
        else T.groups.off_direct


def silent_groups(ctrl: Controller) -> list[tuple[Group, str]]:
    """Включённые группы, рабочий сервер которых не отвечает, и текст об этом."""
    return [(g, state[0]) for g in list(ctrl.store.groups) if g.enabled and (state := no_answer(ctrl, g))]


def rule_target(ctrl: Controller, rule: Rule) -> dict:
    """Куда правило отправляет трафик: target — группа или действие; detail — сервер, пинг и порт или почему группа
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
    if ctrl.ports.route_up(g):   # порт группы правилу не нужен, как и в Routing._target
        state, tone = no_answer(ctrl, g) or ("", GREEN)
        ping = state or ping_text(ctrl.pings.ms.get(srv.id, False))[0] if srv else ""
        name = split_flag(srv.name)[1] if srv else ""
        detail = " · ".join(x for x in (name, ping, f":{g.port}" if g.port else "") if x)
        return out | {"detail": detail, "dot_tone": tone} | ({"detail_tone": tone} if state else {})
    status, tone = group_status(ctrl, g)
    action = fallback if g.enabled or rule.id == OTHERS else off_fate(ctrl)
    return out | {"detail": T.rules.down_state.format(status=status, action=action), "detail_tone": tone,
                  "dot_tone": tone}
