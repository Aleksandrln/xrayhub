"""Страница «Соединения»: соединения роутера sing-box разделами по приложениям — выход (группа, напрямую, отказ),
правило XrayHub, трафик, скорость, время, PID и строка запуска процесса; поиск, сортировка, разрыв, «Сведения».
Меню правила: куда идёт приложение (его правило), правило для папки программы, правило для хоста, изменить
сработавшее правило, группа выхода на странице «Серверы»."""
from __future__ import annotations

import ipaddress
import time
from datetime import timedelta
from typing import TYPE_CHECKING

import slint

from app.services.conns import Conn
from app.state.models import GROUP, OTHERS, Rule
from app.state.rules import app_key, folder_path, pure_path
from common.parser.models import Server
from gui.kit.menu import Item, MenuItem
from common.texts import T, plural
from gui.kit.theme import app_hue, fmt_bytes, fmt_traffic, fmt_uptime
from gui.kit.ui import Rows
from gui.rows import rule_choice
from gui.present import CORES, apps_text, conn_out, conn_rule, exe_name, rule_title
from .groups.shared import warn_group_off

if TYPE_CHECKING:
    from app.controller import Controller
    from gui.window import MainWindow

_REFRESH = timedelta(milliseconds=1500)
# Сортировка: ключ → (ключ соединения, по убыванию). Разделы: name — по имени, total и speed — по сумме
# соединений, остальные — по первому соединению; ядра XrayHub — последними.
_SORTS = {
    "name": (lambda c: c.host, False),
    "out": (lambda c: (c.out, c.host), False),
    "rule": (lambda c: (c.rule_label, c.host), False),
    "total": (lambda c: c.up + c.down, True),
    "speed": (lambda c: c.up_speed + c.down_speed, True),
    "time": (lambda c: c.age, True),
}


def _conns_text(n: int) -> str:
    return plural(n, T.conns.conns_one, T.conns.conns_few, T.conns.conns_many).format(n=n)


def _speed(up: float, down: float) -> str:
    return fmt_traffic(up, down) if up or down else ""


def _conn_row(**fields: object) -> dict:
    """Строка модели ConnRow: все поля структуры, заданы — fields."""
    return {"kind": "conn", "key": "", "letter": "", "hue": 0, "title": "", "count": "", "collapsed": False,
            "host": "", "detail": "", "out": "", "rule": "", "routable": False,
            "up": "", "down": "", "speed": "", "time": "", **fields}


def _distinct(values: list[str]) -> str:
    """Разные значения через запятую, в порядке появления."""
    return ", ".join(dict.fromkeys(values))


class _Conn:
    """Соединение для таблицы: поля строки и ключи сортировки."""

    def __init__(self, ctrl: Controller, c: Conn, now: float) -> None:
        self.raw = c
        self.id = str(c.id)
        self.path = c.chain[0] if c.chain else ""
        self.target = c.host or c.ip  # хост для правила: домен (sniff) или IP назначения
        self.host = f"{self.target}:{c.port}" if self.target else "—"
        self.rule_id = conn_rule(c)
        self.app = CORES if self.rule_id == CORES else exe_name(self.path).lower()
        rule = ctrl.store.rules.get(self.rule_id) if self.rule_id not in ("", CORES) else None
        self.rule_title = T.conns.cores_rule if self.rule_id == CORES else rule_title(rule) if rule else "—"
        self.rule_label = T.conns.inherited.format(rule=self.rule_title) if c.by else self.rule_title
        self.out = conn_out(ctrl, c)
        self.cmdline = ctrl.conns.cmdlines.get(c.pid, "")
        self.up, self.down = c.up, c.down
        speed = ctrl.conns.speeds.get(c.id)
        self.up_speed, self.down_speed = (speed.up, speed.down) if speed else (0.0, 0.0)
        self.age = max(now - c.started / 1000, 0.0)

    def fits(self, query: str) -> bool:
        return any(query in x.lower() for x in (self.path, self.host, self.out, self.rule_label, self.cmdline))

    def info(self) -> list[tuple[str, str]]:
        """Строки «Сведений»: процесс и кто его запустил, адреса, маршрут, трафик, время."""
        c = self.raw
        names = [exe_name(p) or "?" for p in c.chain]
        return [
            (T.conn_info.app, T.conns.cores if self.app == CORES else exe_name(self.path)),
            (T.conn_info.path, self.path),
            (T.conn_info.pid, str(c.pid) if c.pid else ""),
            (T.conn_info.cmdline, self.cmdline),
            (T.conn_info.launched, " → ".join(reversed(names)) if len(names) > 1 else ""),
            (T.conn_info.host, c.host),
            (T.conn_info.dest, f"{c.ip}:{c.port}" if c.ip else ""),
            (T.conn_info.source, c.source),
            (T.conn_info.network, c.network),
            (T.conn_info.out, self.out),
            (T.conn_info.rule, self.rule_label),
            (T.conn_info.inherit, T.conn_info.inherited.format(app=exe_name(c.by)) if c.by else ""),
            (T.conn_info.traffic, T.units.sent.format(size=fmt_bytes(self.up)) + "  "
             + T.units.received.format(size=fmt_bytes(self.down))),
            (T.conn_info.speed, _speed(self.up_speed, self.down_speed)),
            (T.conn_info.started, time.strftime(T.conn_info.time_format, time.localtime(c.started / 1000))),
            (T.conn_info.age, fmt_uptime(int(self.age))),
            (T.conn_info.id, self.id),
        ]

    def row(self) -> dict:
        pid = T.conns.pid.format(pid=self.raw.pid) if self.raw.pid else ""
        return _conn_row(key=self.id, host=self.host, detail=" · ".join(x for x in (pid, self.cmdline) if x),
                         out=self.out, rule=self.rule_label, routable=self.app != CORES,
                         up=T.units.sent.format(size=fmt_bytes(self.up)),
                         down=T.units.received.format(size=fmt_bytes(self.down)),
                         speed=_speed(self.up_speed, self.down_speed), time=fmt_uptime(int(self.age)))


def _is_ip(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
    except ValueError:
        return False
    return True


def _folder(path: str) -> str:
    """Папка программы для правила; "" — путь программы не известен."""
    exe = pure_path(path)
    return folder_path(str(exe.parent)) if exe.is_absolute() else ""


class ConnectionsPage:
    """Опрашивает роутер, только пока на экране она или «Правила» (скорость приложений). Разделы — приложения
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
                 search_edited=self._on_search, menu=self._on_menu, rule_menu=self._on_rule_menu, info=self._on_info)
        self._timer = slint.Timer()
        self._timer.start(slint.TimerMode.Repeated, _REFRESH, self._on_tick)

    @property
    def ctrl(self) -> Controller:
        return self._win.ctrl

    def poll(self) -> None:
        """Строки запуска читаются, только пока открыта эта страница; «Правилам» нужна только скорость."""
        self.ctrl.poll_connections(cmdlines=self._win.page() == "conns")

    def show(self) -> None:
        """Данные контроллера → список. Меняются только изменённые строки. Страница не на экране и «Сведения»
        закрыты — ничего: опрос со страниц правил меняет время и скорость в строках."""
        if not (self._win.on_screen("conns") or self._info_id):
            return
        ctrl, g = self.ctrl, self._win.ui.Conns
        now = time.time()
        conns = [_Conn(ctrl, c, now) for c in ctrl.conns.items]
        self._conns = {c.id: c for c in conns}
        apps = {c.app for c in conns}
        g.summary = "" if not ctrl.tun.running else T.conns.summary.format(
            conns=_conns_text(len(conns)), apps=apps_text(len(apps - {CORES})),
            speed=fmt_traffic(ctrl.conns.traffic.up, ctrl.conns.traffic.down))
        q = g.search.strip().lower()
        sections = self._sections([c for c in conns if not q or c.fits(q)])
        rows = []
        for app, part in sections.items():
            rows.append(self._head(app, part))
            if app not in self._collapsed:
                rows += [c.row() for c in part]
        self._shown = {app: [c.id for c in part] for app, part in sections.items()}
        g.empty = T.conns.off if not ctrl.tun.running else "" if rows else T.common.not_found if q else T.conns.empty
        self._rows.show(rows)
        self._update_info()

    def _sections(self, conns: list[_Conn]) -> dict[str, list[_Conn]]:
        """Ключ приложения → его соединения; разделы и соединения в них — в порядке показа (_SORTS)."""
        key, desc = _SORTS[self._sort]
        out: dict[str, list[_Conn]] = {}
        for c in sorted(conns, key=key, reverse=desc):
            out.setdefault(c.app, []).append(c)

        def place(app: str) -> object:
            if self._sort == "name":
                return app
            return -sum(map(key, out[app])) if self._sort in ("total", "speed") else 0  # 0 — по первому соединению
        return {a: out[a] for a in sorted(out, key=lambda a: (a == CORES, place(a)))}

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
        return _conn_row(kind="head", key=app, letter=title[:1].upper(), hue=app_hue(title), title=title,
                    count=_conns_text(len(part)), collapsed=app in self._collapsed,
                    host=", ".join(exe_name(p) for p in paths) if app == CORES else ", ".join(paths),
                    out=_distinct([c.out for c in part]), rule=_distinct([c.rule_title for c in part]),
                    routable=app != CORES,
                    up=T.units.sent.format(size=fmt_bytes(up)), down=T.units.received.format(size=fmt_bytes(down)),
                    speed=_speed(sum(c.up_speed for c in part), sum(c.down_speed for c in part)))

    # --- обработчики ---

    def _on_tick(self) -> None:
        """На страницах правил — для скорости правил."""
        if self._win.visible and self._win.page() in ("conns", "rules", "sites"):
            self.poll()

    def _on_sort(self, key: str) -> None:
        self._sort = key
        self._win.ui.Conns.sort = f"-{key}" if _SORTS[key][1] else key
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
            self.ctrl.disconnect([int(i) for i in ids])

    def _on_close_all(self) -> None:
        self.ctrl.disconnect()

    def _rule_items(self, key: str) -> list[MenuItem]:
        """Пункты назначения правила для приложения (key — его ключ) или соединения (id): куда идёт приложение,
        правило для его папки и для хоста соединения; сработавшее правило (кроме «Все остальные») и его группа —
        общие у всех соединений раздела."""
        conn = self._conns.get(key)
        part = [conn] if conn else [c for c in self._conns.values() if c.app == key]
        if not part or part[0].app == CORES:
            return []
        first, store = part[0], self.ctrl.store
        exe = exe_name(first.path)
        rule = store.rules.get(first.rule_id) if all(c.rule_id == first.rule_id for c in part) else None
        group = store.groups.get(rule.group_id) if rule and rule.action == GROUP else None
        target = conn.target if conn else ""
        folder = _folder(first.path)
        return [
            bool(exe) and Item(T.conns.route_app.format(app=exe), lambda: self._on_route_app(exe, first.path),
                               "rules"),
            bool(folder) and Item(T.conns.folder_rule.format(folder=exe_name(folder)),
                                  lambda: self._on_folder_rule(folder), "folder"),
            bool(target) and store.settings.debug
            and Item(T.conns.host_rule.format(host=target), lambda: self._on_host_rule(key), "plus"),
            rule is not None and rule.id != OTHERS and Item(T.conns.edit_rule.format(rule=rule_title(rule)),
                                                            lambda: self._on_edit_rule(rule.id), "pencil"),
            group is not None and Item(T.conns.show_group, lambda: self._on_show_group(group.id), "go"),
        ]

    def _on_rule_menu(self, key: str) -> None:
        c = self._conns.get(key)
        self._win.menu(self._rule_items(key), c.host if c else self._title(key))

    def _app_path(self, app: str) -> str | None:
        """Путь exe раздела; "" — процесс не найден, None — раздела нет."""
        return next((c.path for c in self._conns.values() if c.app == app), None)

    def _title(self, app: str) -> str:
        return exe_name(self._app_path(app) or "") or T.conns.no_process

    def _on_menu(self, key: str) -> None:
        """Правый клик: key — id соединения или ключ приложения (раздел)."""
        win = self._win
        rule_items = self._rule_items(key)
        if not (c := self._conns.get(key)):
            if (path := self._app_path(key)) is not None:
                win.menu([
                    *rule_items,
                    bool(rule_items) and "-",
                    bool(path) and Item(T.conns.copy_path, lambda: win.on_copy(path), "copy"),
                    Item(T.conns.close, lambda: self._on_close(key), "close", danger=True),
                ], self._title(key))
            return
        conn_id = key
        win.menu([
            Item(T.conns.details, lambda: self._on_info(conn_id), "info"),
            *rule_items,
            bool(rule_items) and "-",
            Item(T.conns.copy_host, lambda: win.on_copy(c.host), "copy"),
            bool(c.cmdline) and Item(T.conns.copy_cmdline, lambda: win.on_copy(c.cmdline), "copy"),
            bool(c.path) and Item(T.conns.copy_path, lambda: win.on_copy(c.path), "copy"),
            "-",
            Item(T.conns.close, lambda: self._on_close(conn_id), "close", danger=True),
        ], c.host)

    def _on_info(self, conn_id: str) -> None:
        if c := self._conns.get(conn_id):
            self._info_id, self._info_items = conn_id, c.info()
            self._win.dialogs.info(c.host, self._info_items)

    def _on_route_app(self, exe: str, path: str) -> None:
        """«Через» для своего правила приложения; его нет — оно создаётся при выборе цели (Rules.app_rule)."""
        rule = self.ctrl.store.rules.own(exe)
        self._win.dialogs.target(T.target.title.format(app=rule_title(rule) if rule else exe), rule_choice(rule),
                                 lambda group_id: self._on_app_group(exe, path, group_id),
                                 lambda server: self._on_app_server(exe, path, server),
                                 lambda action: self._on_app_action(exe, path, action))

    def _on_app_group(self, exe: str, path: str, group_id: str) -> None:
        rule = self.ctrl.rules.app_rule(exe, path)
        self.ctrl.rules.route_to_group(rule.id, group_id)
        warn_group_off(self._win, rule.id)

    def _on_app_server(self, exe: str, path: str, server: Server) -> None:
        rule = self.ctrl.rules.app_rule(exe, path)
        if not self.ctrl.apps.move_to_server({rule.id: []}, server):  # уже там — сохранить включение правила
            self.ctrl.rules.set_enabled(rule.id, True)
        warn_group_off(self._win, rule.id)

    def _on_app_action(self, exe: str, path: str, action: str) -> None:
        self.ctrl.rules.route_direct(self.ctrl.rules.app_rule(exe, path).id, action)

    def _on_show_group(self, group_id: str) -> None:
        self._win.show_group(group_id)

    def _on_edit_rule(self, rule_id: str) -> None:
        if rule := self.ctrl.store.rules.get(rule_id):
            self._win.dialogs.rule(self._on_rule_saved, rule)

    def _on_rule_saved(self, rule: Rule) -> None:
        self.ctrl.rules.save(rule)
        warn_group_off(self._win, rule.id)

    def _on_folder_rule(self, folder: str) -> None:
        """Правило, в котором эта папка уже есть, или новое с ней, действие не выбрано."""
        rule = self.ctrl.store.rules.for_app(app_key(folder))
        self._win.dialogs.rule(self._on_rule_saved, rule or Rule(processes=[folder], action=""), new=not rule)

    def _on_host_rule(self, conn_id: str) -> None:
        """Новое правило адресов и сетей: хост соединения, действие не выбрано; встаёт первым (Rules.add_site_first)."""
        if not (c := self._conns.get(conn_id)):
            return
        target = c.target
        draft = Rule(action="")
        if _is_ip(target):
            draft.ip_cidr = [str(ipaddress.ip_network(target))]
        else:
            draft.domains = [target]
        self._win.dialogs.rule(self._on_host_rule_saved, draft, new=True)

    def _on_host_rule_saved(self, rule: Rule) -> None:
        self.ctrl.rules.add_site_first(rule)
        warn_group_off(self._win, rule.id)
