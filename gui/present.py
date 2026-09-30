"""Состояние контроллера и данные → текст для виджетов."""
from __future__ import annotations

import re

from app.controller import Controller
from app.models import Binding
from app.store import MANUAL
from common.parser.models import Server
from engine.core import State
from .kit.texts import T

_FLAG = re.compile("([\U0001F1E6-\U0001F1FF])([\U0001F1E6-\U0001F1FF])")
_ASTRAL = re.compile("[\U00010000-\U0010FFFF️‍]")


def binding_status(ctrl: Controller, b: Binding) -> str:
    if not b.enabled:
        return T.status.off
    if b.port in ctrl.port_errors:
        return ctrl.port_errors[b.port]
    if not ctrl.store.resolve(b):
        return T.status.server_missing
    st = ctrl.core_state
    if st == State.RUNNING:
        if b.port not in ctrl.core.active:
            return T.status.applying
        if s := ctrl.stats.get(b.port):
            return T.status.traffic.format(up=_fmt_speed(s["up"]), down=_fmt_speed(s["down"]))
        return T.status.running
    if st in (State.STARTING, State.RESTARTING):
        return T.status.starting
    if st == State.FAILED:
        return T.status.failed
    return T.status.waiting


def group_title(ctrl: Controller, sub_id: str) -> str:
    if sub_id == MANUAL:
        return T.subs.manual
    sub = ctrl.store.subscription(sub_id)
    return sub.name if sub else ""


def core_status(ctrl: Controller, sys_stats: dict, version: str) -> str:
    st = ctrl.core_state
    text = {State.RUNNING: T.core.running, State.STARTING: T.core.starting, State.RESTARTING: T.core.restarting,
            State.FAILED: T.core.failed, State.STOPPED: T.core.stopped}[st]
    if st == State.RUNNING:
        if version:
            text += " · " + " ".join(version.split()[:2])  # «Xray 26.3.27»
        if sys_stats:
            mem = sys_stats.get("Sys") or sys_stats.get("Alloc") or 0
            text += f" · {_fmt_bytes(mem)} · {_fmt_uptime(int(sys_stats.get('Uptime', 0)))}"
    if st == State.FAILED and ctrl.core_detail:
        text += ": " + ctrl.core_detail.splitlines()[0][:120]
    return text


def split_flag(name: str) -> tuple[str, str]:
    """'🇧🇷 Brazil 🚀' → ('BR', 'Brazil'): код страны для картинки флага, прочие символы вне BMP убираются
    (Tk на Windows их не рисует)."""
    cc = ""
    if m := _FLAG.search(name):
        cc = "".join(chr(ord(c) - 0x1F1E6 + ord("A")) for c in m.groups())
        name = name[:m.start()] + name[m.end():]
    return cc, " ".join(_ASTRAL.sub("", name).split())


def server_lines(s: Server) -> tuple[str, str]:
    """Код страны и текст строки списка серверов: имя, под ним описание («имя · описание» из подписки) или протокол."""
    cc, name = split_flag(s.name)
    name, _, desc = name.partition(" · ")
    return cc, f"{name or s.name}\n{desc or s.label}"


def plain(text: str) -> str:
    """Все флаги → коды стран, прочие символы вне BMP убираются (для сообщений с именами серверов)."""
    text = _FLAG.sub(lambda m: "".join(chr(ord(c) - 0x1F1E6 + ord("A")) for c in m.groups()), text)
    return _ASTRAL.sub("", text)


def ping_text(ms: int | None | bool) -> str:
    """-1 — идёт проверка, None — недоступен, False (нет ключа) — не проверялся."""
    if ms is False:
        return ""
    if ms == -1:
        return "…"
    if ms is None:
        return "n/a"
    return f"{ms} мс"


def _fmt_speed(bps: float) -> str:
    return _fmt_bytes(bps) + "/с"


def _fmt_bytes(n: float) -> str:
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024 or unit == "ГБ":
            return f"{n:.0f} {unit}" if unit == "Б" else f"{n:.1f} {unit}"
        n /= 1024
    return ""


def _fmt_uptime(sec: int) -> str:
    if sec < 60:
        return f"{sec} с"
    if sec < 3600:
        return f"{sec // 60} мин"
    return f"{sec // 3600} ч {sec % 3600 // 60} мин"
