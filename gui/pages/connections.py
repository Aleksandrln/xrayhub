"""Страница «Соединения»: соединения sing-box из Clash API разделами по приложениям — выход (группа или напрямую),
правило XrayHub, трафик, скорость, время, PID и строка запуска процесса; поиск, сортировка, разрыв, «Сведения»."""
from __future__ import annotations

import re
import time
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

import slint

from app.services.conns import Proc
from gui.kit.menu import Item
from gui.kit.texts import T
from gui.kit.theme import app_hue, fmt_bytes, fmt_traffic, fmt_uptime, plural
from gui.kit.ui import Rows
from gui.present import CORES, apps_text, conn_out, conn_rule, exe_name, rule_title

if TYPE_CHECKING:
    from app.controller import Controller
    from gui.window import MainWindow

_REFRESH = timedelta(milliseconds=1500)
_FRACTION = re.compile(r"(\.\d{6})\d+")  # наносекунды в start: fromisoformat понимает не больше 6 знаков
# Сортировка: ключ → (ключ соединения, по убыванию). Разделы: name — по имени, total и speed — по сумме
# соединений, остальные — по первому соединению; ядра XrayHub — последними.
_SORTS = {
    "name": (lambda c: c.host, False),
    "out": (lambda c: (c.out, c.host), False),
    "rule": (lambda c: (c.rule, c.host), False),
    "total": (lambda c: c.up + c.down, True),
    "speed": (lambda c: c.up_speed + c.down_speed, True),
    "time": (lambda c: c.age, True),
}


def _endpoint(ip: str | None, port: object) -> str:
    return f"{ip}:{port}" if ip else ""


def _host(meta: dict) -> str:
    host = meta.get("host") or meta.get("destinationIP") or ""
    return f"{host}:{meta.get('destinationPort', '')}" if host else "—"


def _started(start: str) -> float:
    """start из Clash API (RFC 3339) → время Unix; не разобрать — 0."""
    try:
        return datetime.fromisoformat(_FRACTION.sub(r"\1", start).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _conns_text(n: int) -> str:
    return plural(n, T.conns.conns_one, T.conns.conns_few, T.conns.conns_many).format(n=n)


def _speed(up: float, down: float) -> str:
    return fmt_traffic(up, down) if up or down else ""


def _distinct(values: list[str]) -> str:
    """Разные значения через запятую, в порядке появления."""
    return ", ".join(dict.fromkeys(values))


class _Conn:
    """Соединение для таблицы: поля строки и ключи сортировки."""

    def __init__(self, ctrl: Controller, c: dict, now: float) -> None:
        meta = c.get("metadata") or {}
        self.raw = c
        self.id = c.get("id", "")
        self.path = meta.get("processPath", "")
        self.rule_id = conn_rule(c)
        self.app = CORES if self.rule_id == CORES else exe_name(self.path).lower()
        rule = ctrl.store.rules.get(self.rule_id) if self.rule_id not in ("", CORES) else None
        self.rule = T.conns.cores_rule if self.rule_id == CORES else rule_title(rule) if rule else "—"
        self.host, self.out = _host(meta), conn_out(ctrl, self.rule_id)
        self.proc = ctrl.conns.procs.get(self.id) or Proc()
        self.up, self.down = c.get("upload", 0), c.get("download", 0)
        speed = ctrl.conns.speeds.get(self.id)
        self.up_speed, self.down_speed = (speed.up, speed.down) if speed else (0.0, 0.0)
        self.started = _started(c.get("start", ""))
        self.age = now - self.started if self.started else 0.0

    def fits(self, query: str) -> bool:
        return any(query in x.lower() for x in (self.path, self.host, self.out, self.rule, self.proc.cmdline))

    def info(self) -> list[tuple[str, str]]:
        """Строки «Сведений»: процесс, адреса, маршрут sing-box, трафик, время."""
        c, meta = self.raw, self.raw.get("metadata") or {}
        started = time.strftime(T.conn_info.time_format, time.localtime(self.started)) if self.started else ""
        return [
            (T.conn_info.app, T.conns.cores if self.app == CORES else exe_name(self.path)),
            (T.conn_info.path, self.path),
            (T.conn_info.pid, str(self.proc.pid) if self.proc.pid else ""),
            (T.conn_info.cmdline, self.proc.cmdline),
            (T.conn_info.host, meta.get("host", "")),
            (T.conn_info.dest, _endpoint(meta.get("destinationIP"), meta.get("destinationPort"))),
            (T.conn_info.source, _endpoint(meta.get("sourceIP"), meta.get("sourcePort"))),
            (T.conn_info.network, " · ".join(x for x in (meta.get("network"), meta.get("type")) if x)),
            (T.conn_info.out, self.out),
            (T.conn_info.rule, self.rule),
            (T.conn_info.chain, " → ".join(c.get("chains") or [])),
            (T.conn_info.sing_rule, " ".join(x for x in (c.get("rule", ""), c.get("rulePayload", "")) if x)),
            (T.conn_info.traffic, T.conns.up.format(size=fmt_bytes(self.up)) + "  "
             + T.conns.down.format(size=fmt_bytes(self.down))),
            (T.conn_info.speed, _speed(self.up_speed, self.down_speed)),
            (T.conn_info.started, started),
            (T.conn_info.age, fmt_uptime(int(self.age)) if self.age else ""),
            (T.conn_info.id, self.id),
        ]

    def row(self) -> dict:
        pid = T.conns.pid.format(pid=self.proc.pid) if self.proc.pid else ""
        return {"kind": "conn", "key": self.id, "host": self.host,
                "detail": " · ".join(x for x in (pid, self.proc.cmdline) if x), "out": self.out, "rule": self.rule,
                "up": T.conns.up.format(size=fmt_bytes(self.up)),
                "down": T.conns.down.format(size=fmt_bytes(self.down)), "speed": _speed(self.up_speed, self.down_speed),
                "time": fmt_uptime(int(self.age)) if self.age else ""}


class ConnectionsPage:
    """Опрашивает Clash API, только пока на экране она или «Правила» (скорость приложений). Разделы — приложения
    (по имени exe), ядра XrayHub — отдельным разделом, свёрнутым по умолчанию."""

    def __init__(self, win: "MainWindow") -> None:
        self._win = win
        self._rows = Rows()
        self._sort = "name"
        self._collapsed = {CORES}  # свёрнутые разделы, до выхода из приложения
        self._shown: dict[str, list[str]] = {}  # ключ приложения → id его соединений, прошедших поиск
        self._conns: dict[str, _Conn] = {}  # id → соединение последнего показа (меню)
        self._info_id = ""  # id соединения в открытых «Сведениях»
        self._info_items: list[tuple[str, str]] = []
        g = win.ui.Conns
        g.rows = self._rows
        g.sort = self._sort
        win.bind(g, close=self._on_close, close_all=self._on_close_all, fold=self._on_fold, sort_by=self._on_sort,
                 search_edited=self._on_search, menu=self._on_menu, info=self._on_info)
        self._timer = slint.Timer()
        self._timer.start(slint.TimerMode.Repeated, _REFRESH, self._on_tick)

    @property
    def ctrl(self) -> Controller:
        return self._win.ctrl

    def poll(self) -> None:
        """Процессы соединений ищутся, только пока открыта эта страница; «Правилам» нужна только скорость."""
        self.ctrl.poll_connections(procs=self._win.page() == "conns")

    def show(self) -> None:
        """Данные контроллера → список. Меняются только изменённые строки."""
        ctrl, g = self.ctrl, self._win.ui.Conns
        now = time.time()
        conns = [_Conn(ctrl, c, now) for c in ctrl.conns.items]
        self._conns = {c.id: c for c in conns}
        apps = {c.app for c in conns}
        g.summary = "" if ctrl.tun.api is None else T.conns.summary.format(
            conns=_conns_text(len(conns)), apps=apps_text(len(apps - {CORES})),
            speed=fmt_traffic(ctrl.conns.traffic.up, ctrl.conns.traffic.down))
        q = g.search.strip().lower()
        key, desc = _SORTS[self._sort]
        sections: dict[str, list[_Conn]] = {}
        for c in sorted((c for c in conns if not q or c.fits(q)), key=key, reverse=desc):
            sections.setdefault(c.app, []).append(c)
        if self._sort == "name":
            order = sorted(sections, key=lambda a: (a == CORES, a))
        elif self._sort in ("total", "speed"):
            order = sorted(sections, key=lambda a: (a == CORES, -sum(map(key, sections[a]))))
        else:  # dict хранит порядок появления — по первому соединению
            order = sorted(sections, key=lambda a: a == CORES)
        rows = []
        for app in order:
            part = sections[app]
            rows.append(self._head(app, part))
            if app not in self._collapsed:
                rows += [c.row() for c in part]
        self._shown = {app: [c.id for c in part] for app, part in sections.items()}
        g.empty = T.conns.off if ctrl.tun.api is None else "" if rows else T.conns.not_found if q else T.conns.empty
        self._rows.show(rows)
        self._update_info()

    def _update_info(self) -> None:
        """Открытые «Сведения» — по новому опросу; соединение закрыто — последние значения и пометка."""
        if self._info_id and self._win.dialogs.showing() != "info":
            self._info_id = ""
        if self._info_id:
            if c := self._conns.get(self._info_id):
                self._info_items = c.info()
            self._win.dialogs.info_update(self._info_items, "" if c else T.conn_info.closed)

    def _head(self, app: str, part: list[_Conn]) -> dict:
        first = part[0]
        title = T.conns.cores if app == CORES else exe_name(first.path) or T.conns.no_process
        paths = sorted({c.path for c in part if c.path})
        up, down = sum(c.up for c in part), sum(c.down for c in part)
        return {"kind": "head", "key": app, "letter": title[:1].upper(), "hue": app_hue(title), "title": title,
                "count": _conns_text(len(part)), "collapsed": app in self._collapsed,
                "host": ", ".join(exe_name(p) for p in paths) if app == CORES else ", ".join(paths),
                "detail": "", "out": _distinct([c.out for c in part]), "rule": _distinct([c.rule for c in part]),
                "up": T.conns.up.format(size=fmt_bytes(up)), "down": T.conns.down.format(size=fmt_bytes(down)),
                "speed": _speed(sum(c.up_speed for c in part), sum(c.down_speed for c in part)), "time": ""}

    # --- обработчики ---

    def _on_tick(self) -> None:
        """На странице «Правила» — для скорости приложений."""
        if self._win.visible and self._win.page() in ("conns", "rules"):
            self.poll()

    def _on_sort(self, key: str) -> None:
        self._sort = self._win.ui.Conns.sort = key
        self.show()

    def _on_search(self, _text: str) -> None:
        self.show()

    def _on_fold(self, app: str) -> None:
        self._collapsed ^= {app}
        self.show()

    def _on_close(self, key: str) -> None:
        """key — id соединения или ключ приложения (все его соединения, прошедшие поиск)."""
        ids = self._shown.get(key) or ([key] if key in self._conns else [])
        if ids:
            self.ctrl.disconnect(ids)

    def _on_close_all(self) -> None:
        self.ctrl.disconnect()

    def _on_menu(self, conn_id: str) -> None:
        if not (c := self._conns.get(conn_id)):
            return
        win = self._win
        win.menu([
            Item(T.conns.details, lambda: self._on_info(conn_id), "info"),
            Item(T.conns.copy_host, lambda: win.on_copy(c.host), "copy"),
            bool(c.proc.cmdline) and Item(T.conns.copy_cmdline, lambda: win.on_copy(c.proc.cmdline), "copy"),
            bool(c.path) and Item(T.conns.copy_path, lambda: win.on_copy(c.path), "copy"),
            "-",
            Item(T.conns.close, lambda: self._on_close(conn_id), "close", danger=True),
        ], c.host)

    def _on_info(self, conn_id: str) -> None:
        if c := self._conns.get(conn_id):
            self._info_id, self._info_items = conn_id, c.info()
            self._win.dialogs.info(c.host, self._info_items)
