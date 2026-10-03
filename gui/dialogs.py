"""Модальные диалоги (ui/dialogs.slint): подписка, переименование группы, правило, цель правила, объединение
автогрупп; поверх них —
панель серверов (`_ServerPanel`), выбор запущенного приложения (`_AppPicker`) и подтверждение. Открыт один диалог:
кнопка «OK» и Esc идут в его обработчики. Слой хранит колбэк открывшего его вызова до следующего открытия."""
from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from dataclasses import replace
from pathlib import PureWindowsPath
from typing import TYPE_CHECKING

import slint

from app.models import AUTO_GROUP, DEFAULT_UA, GROUP, Group, Rule, Subscription
from common import winapi
from common.parser.models import Server
from common.parser.parse import subscription_url
from engine.singconf import BLOCK, DIRECT
from .kit.flags import flag
from .kit.texts import T
from .kit.theme import GREEN, GREY, ping_text, plural, split_flag
from .present import action_name, group_choice, group_status, group_title, rule_title, source_title

if TYPE_CHECKING:
    from app.controller import Controller
    from .window import MainWindow


# Сколько быстрых по пингу серверов без поиска: в выборе цели правила и в выборе сервера автогруппы.
_FAST_SERVERS = 3
_FAST_AUTO = 4
_WARN_H = 62  # плашка внизу панели серверов с отступом (ServerPanel в dialogs.slint)
_ALL = "*"    # строка «Все серверы» в панели серверов


def _target_row(**fields: object) -> dict:
    """Строка TargetRow: по умолчанию — цель без пояснения."""
    return {"kind": "item", "title": "", "detail": "", "right": "", "right_tone": GREY, "dot_tone": "",
            "flag": flag(""), "has_flag": False, "current": False, "note": "", "disabled": False,
            "collapsed": False, "warn": ""} | fields


def _server_item(ctrl: Controller, srv: Server, detail: str = "", **fields: object) -> dict:
    """Строка сервера: флаг, имя, пинг."""
    cc, name = split_flag(srv.name)
    ping, tone = ping_text(ctrl.pings.ms.get(srv.id, False))
    return _target_row(title=name or srv.name, detail=detail, right=ping, right_tone=tone, flag=flag(cc),
                       has_flag=True, **fields)


def _fastest(ctrl: Controller, n: int, skip: Callable[[Server], bool]) -> list[Server]:
    """n доступных серверов всех подписок с наименьшим пингом."""
    store, pings = ctrl.store, ctrl.pings.ms
    alive = [s for sid in store.sources() for s in store.servers.get(sid, [])
             if isinstance(pings.get(s.id), int) and pings[s.id] >= 0 and not skip(s)]
    return sorted(alive, key=lambda s: pings[s.id])[:n]


def _row_height(row: dict) -> int:
    """Высота строки TargetItem (dialogs.slint)."""
    if row["kind"] in ("label", "sep"):
        return 26 if row["kind"] == "label" else 9
    if row["kind"] in ("more", "head"):
        return 34
    return 36 if not row["detail"] and row["has_flag"] else 44


def _split(text: str) -> list[str]:
    return [x for x in re.split(r"[\s,;]+", text) if x]


class Dialogs:
    def __init__(self, win: MainWindow) -> None:
        self._win = win
        self._g = win.ui.Dialogs
        self._g.can_browse = winapi.IS_WINDOWS
        self._panel = _ServerPanel(win)
        self._picker = _AppPicker(win)
        self._ok: Callable[[], None] = self._close        # «OK» открытого диалога
        self._yes: Callable[[], None] | None = None       # подтверждение
        # цель правила: правило, обработчики по виду цели, (вид, значение) строк списка
        self._target_rule: Rule = Rule()
        self._route_handlers: dict[str, Callable] = {}
        self._targets: list[tuple | None] = []
        self._merge: tuple[Group, Group] | None = None  # автогруппы окна объединения: цель, источник
        win.bind(self._g, ok=self._on_ok, cancel=self._on_cancel, generate_hwid=self._on_generate_hwid,
                 browse=self._on_browse, running=self._on_running, confirmed=self._on_confirmed,
                 target_edited=self._on_target_edited, target_pick=self._on_target_pick,
                 merge_picked=self._on_merge_picked)

    def _open(self, kind: str, title: str, ok_text: str, on_ok: Callable[[], None]) -> None:
        g = self._g
        g.title, g.ok_text, g.error = title, ok_text, ""
        self._ok = on_ok
        g.open = kind

    def _close(self) -> None:
        self._g.open = ""
        self._panel.close()

    def _error(self, text: str) -> None:
        self._g.error = text

    # --- подписка ---

    def subscription(self, on_save: Callable[[Subscription], None], sub: Subscription | None = None) -> None:
        """on_save получает новую подписку или копию sub с тем же id."""
        g = self._g
        g.url, g.sub_name = (sub.url, sub.name) if sub else ("", "")
        g.ua, g.hwid = (sub.user_agent, sub.hwid) if sub else (DEFAULT_UA, "")
        self._open("sub", T.sub_dialog.title_edit if sub else T.sub_dialog.title_new,
                   T.dialog.save if sub else T.dialog.add, lambda: self._on_sub_ok(sub, on_save))

    def _on_sub_ok(self, sub: Subscription | None, on_save: Callable[[Subscription], None]) -> None:
        g = self._g
        raw = g.url.strip()
        url = subscription_url(raw) or (raw if raw.startswith(("http://", "https://")) else "")
        if not url:
            self._error(T.sub_dialog.url_error)
            return
        name, ua, hwid = g.sub_name.strip(), g.ua.strip() or DEFAULT_UA, g.hwid.strip()
        if sub:
            sub = replace(sub, name=name or sub.name, url=url, user_agent=ua, hwid=hwid)
        else:
            sub = Subscription(name, url, ua, hwid)
        self._close()
        on_save(sub)

    # --- группа ---

    def rename(self, group: Group, on_save: Callable[[str, str], str]) -> None:
        """on_save(id, имя) → '' или ошибка (под полем)."""
        self._g.group_name = group.name
        self._open("rename", T.rename_dialog.title, T.dialog.save, lambda: self._on_rename_ok(group, on_save))

    def _on_rename_ok(self, group: Group, on_save: Callable[[str, str], str]) -> None:
        if err := on_save(group.id, self._g.group_name):
            self._error(err)
        else:
            self._close()

    def pin_server(self, group: Group, on_pick: Callable[[Server], None]) -> None:
        """Панель «Закрепить сервер» рядом с меню: закреплённые серверы группы неактивны, свободный подписан."""
        found = self._win.ctrl.store.locate(group)
        marks = {(srv.source, srv.id): {"note": T.target.free, "disabled": False} if r is group.free
                 else {"note": T.target.pinned, "disabled": True}
                 for r in group.refs if (srv := found.get(r.server_id))}
        self._panel.open(marks, on_pick)

    def auto_server(self, group: Group | None, on_pick: Callable[[Server], None], merge: bool) -> None:
        """Выбор сервера автогруппы: текущий и быстрые по пингу, «Все серверы» — по подпискам, поиск — плоский
        список. Сервер другой автогруппы подписан её портом и приложениями; merge — при наведении на него
        плашка о слиянии. Без group — сразу серверы по подпискам."""
        self._panel.open({}, on_pick, group, merge)

    def merge(self, target: Group, source: Group, on_merge: Callable[[Group, Group], None]) -> None:
        """«Объединить автогруппы»: какую оставить (по умолчанию target), сводка по выбору;
        on_merge(оставшаяся, удаляемая)."""
        self._merge = (target, source)
        self._g.merge_options = slint.ListModel([self._merge_option(g) for g in self._merge])
        self._on_merge_picked(0)
        self._open("merge", T.merge_dialog.title, T.merge_dialog.ok, lambda: self._on_merge_ok(on_merge))

    def _merge_option(self, g: Group) -> dict:
        ctrl = self._win.ctrl
        srv = ctrl.store.resolve(g)
        cc, name = split_flag(srv.name if srv else g.name)
        ping = ping_text(ctrl.pings.ms.get(srv.id, False) if srv else False)[0]
        detail = " · ".join(x for x in (f":{g.port}", group_status(ctrl, g)[0], ping) if x)
        return {"name": name or g.name, "detail": detail, "flag": flag(cc), "has_flag": bool(cc)}

    def _on_merge_picked(self, index: int) -> None:
        """Сводка: приложения удаляемой → оставшаяся, приложения оставшейся остаются, порт удаляемой свободен."""
        if not self._merge or index not in (0, 1):
            return
        store, g = self._win.ctrl.store, self._g
        keep, gone = self._merge[index], self._merge[1 - index]
        stay = [rule_title(r) for r in store.rules_of(keep)]
        g.merge_pick = index
        g.merge_move = T.merge_dialog.move.format(apps=", ".join(rule_title(r) for r in store.rules_of(gone)),
                                                  target=group_title(keep))
        g.merge_stay = plural(len(stay), T.merge_dialog.stay_one, T.merge_dialog.stay,
                              T.merge_dialog.stay).format(apps=", ".join(stay))
        g.merge_port = T.merge_dialog.port.format(port=gone.port)

    def _on_merge_ok(self, on_merge: Callable[[Group, Group], None]) -> None:
        if self._merge:
            keep, gone = self._merge[self._g.merge_pick], self._merge[1 - self._g.merge_pick]
            self._close()
            on_merge(keep, gone)

    # --- правило ---

    def rule(self, on_save: Callable[[Rule], None], rule: Rule | None = None) -> None:
        """on_save получает новое правило или копию rule с тем же id."""
        g, ctrl = self._g, self._win.ctrl
        r = rule or Rule()
        g.rule_name, g.procs = r.name, "\n".join(r.processes)
        g.domains, g.ip, g.ports = ", ".join(r.domains), ", ".join(r.ip_cidr), ", ".join(map(str, r.ports))
        groups = ctrl.store.groups
        choices = [(DIRECT, ""), (BLOCK, "")] + [(GROUP, x.id) for x in groups]  # (action, group_id) пунктов
        g.actions = slint.ListModel([action_name(DIRECT), action_name(BLOCK)] + [group_choice(x) for x in groups])
        current = (r.action, r.group_id if r.action == GROUP else "")
        g.action = choices.index(current) if current in choices else -1
        g.down = 0 if r.on_port_down == BLOCK else 1
        self._open("rule", T.rule_dialog.title_edit if rule else T.rule_dialog.title_new,
                   T.dialog.save if rule else T.dialog.add, lambda: self._on_rule_ok(r, choices, on_save))

    def _on_rule_ok(self, r: Rule, choices: list[tuple[str, str]], on_save: Callable[[Rule], None]) -> None:
        g = self._g
        if not 0 <= g.action < len(choices):
            self._error(T.rule_dialog.no_action)
            return
        action, group_id = choices[g.action]
        ports = [int(p) if p.isdigit() else p for p in _split(g.ports)]
        domains = [d.lower().removeprefix("*") for d in _split(g.domains)]
        rule = replace(r, name=g.rule_name.strip(),
                       processes=[x.strip().strip('"') for x in g.procs.splitlines() if x.strip().strip('"')],
                       domains=domains, ip_cidr=_split(g.ip), ports=ports, action=action, group_id=group_id,
                       on_port_down=BLOCK if g.down == 0 else DIRECT)
        if err := self._win.ctrl.check_rule(rule):
            self._error(err)
            return
        self._close()
        on_save(rule)

    def _add_process(self, name: str) -> None:
        lines = [x.strip() for x in self._g.procs.splitlines() if x.strip()]
        if name.lower() not in {x.lower() for x in lines}:
            lines.append(name)
        self._g.procs = "\n".join(lines)

    def _on_browse(self) -> None:
        self._win.pick_file(T.rule_dialog.title_new, [(T.rule_dialog.exe_files, "*.exe"),
                                                      (T.settings.all_files, "*.*")], self._on_picked_exe)

    def _on_picked_exe(self, path: str) -> None:
        self._add_process(PureWindowsPath(path).name)

    def _on_running(self) -> None:
        self._picker.open(self._add_process)

    # --- куда идёт приложение ---

    def target(self, rule: Rule, on_group: Callable[[str, str], None], on_server: Callable[[str, Server], None],
               on_action: Callable[[str, str], None]) -> None:
        """Цель правила: группа (on_group(id правила, id группы)), отдельный сервер — его автогруппа
        (on_server(id правила, сервер)), DIRECT или BLOCK (on_action(id правила, действие))."""
        self._target_rule = rule
        self._route_handlers = {"group": on_group, "server": on_server, "action": on_action}
        self._g.target_search = ""
        self._show_targets()
        self._open("target", T.target.title.format(app=rule_title(rule)), "", self._close)

    def _show_targets(self) -> None:
        """Без поиска: группы, серверы автогрупп, _FAST_SERVERS быстрых по пингу и «Все серверы…» (меню по
        подпискам); с поиском — все подходящие серверы."""
        ctrl, store, r = self._win.ctrl, self._win.ctrl.store, self._target_rule
        q = self._g.target_search.strip().lower()
        current = store.group(r.group_id) if r.action == GROUP else None
        rows: list[dict] = []
        self._targets = []

        def add(action: tuple | None, row: dict) -> None:
            self._targets.append(action)
            rows.append(row)

        groups = [g for g in store.manual_groups() if not q or q in group_title(g).lower()]
        if groups:
            add(None, _target_row(kind="label", title=T.target.groups))
        for g in groups:
            srv = store.resolve(g)
            detail = split_flag(srv.name)[1] if srv else T.status.empty
            if not g.enabled:
                detail = f"{detail} · {T.status.off}"
            add(("group", g.id), _target_row(title=group_title(g), detail=detail, right=f":{g.port}" if g.port else "",
                                             dot_tone=GREEN if ctrl.group_up(g) else GREY, current=g is current))

        autos = [(g, srv) for g in store.auto_groups() if (srv := store.resolve(g))]
        taken = {(srv.source, srv.id) for _, srv in autos}
        if q:
            extra = [s for sid in store.sources() for s in store.servers.get(sid, [])
                     if q in s.name.lower() and (s.source, s.id) not in taken]
        else:
            extra = _fastest(ctrl, _FAST_SERVERS, lambda s: (s.source, s.id) in taken)
        autos = [(g, srv) for g, srv in autos if not q or q in srv.name.lower()]
        if autos or extra or not q:
            add(None, _target_row(kind="label", title=T.target.server))
        for g, srv in autos:
            others = [rule_title(x) for x in store.rules_of(g) if x.id != r.id]
            note = T.target.auto_note.format(port=g.port, apps=", ".join(others)) if others else \
                T.target.auto_only.format(port=g.port)
            if g is current and others:
                note = T.target.auto_more.format(port=g.port, apps=", ".join(others))
            add(("server", srv), _server_item(ctrl, srv, note, current=g is current))
        for srv in extra:
            add(("server", srv), _server_item(ctrl, srv, source_title(ctrl, srv.source)))
        if not q:
            add(("all", ""), _target_row(title=T.target.all_servers, kind="more"))
        add(None, _target_row(kind="sep"))
        add(("action", DIRECT), _target_row(title=action_name(DIRECT), current=r.action == DIRECT))
        add(("action", BLOCK), _target_row(title=action_name(BLOCK), current=r.action == BLOCK))
        self._g.target_items = slint.ListModel(rows)

    def _all_servers(self) -> None:
        """Панель у «Все серверы…»; сервер автогруппы правила отмечен."""
        store = self._win.ctrl.store
        current = store.group(self._target_rule.group_id) if self._target_rule.action == GROUP else None
        working = store.resolve(current) if current and current.kind == AUTO_GROUP else None
        self._panel.open({(working.source, working.id): {"current": True}} if working else {},
                         self._on_target_server)

    def _on_target_edited(self, _text: str) -> None:
        self._show_targets()

    def _on_target_pick(self, index: int) -> None:
        if not 0 <= index < len(self._targets) or not (action := self._targets[index]):
            return
        kind, value = action
        if kind == "all":
            self._all_servers()
            return
        self._close()
        self._route_handlers[kind](self._target_rule.id, value)

    def _on_target_server(self, server: Server) -> None:
        self._close()
        self._route_handlers["server"](self._target_rule.id, server)

    # --- выбор запущенного приложения ---

    def pick_app(self, on_pick: Callable[[str], None]) -> None:
        """Список запущенных приложений; on_pick получает имя exe."""
        self._picker.open(on_pick)

    # --- подтверждение ---

    def confirm(self, title: str, text: str, on_yes: Callable[[], None]) -> None:
        g = self._g
        self._yes = on_yes
        g.confirm_title, g.confirm_ok = title, T.dialog.delete
        g.confirm = text

    def _on_confirmed(self) -> None:
        self._g.confirm = ""
        if self._yes:
            self._yes()

    # --- кнопки диалога ---

    def _on_ok(self) -> None:
        self._ok()

    def _on_cancel(self) -> None:
        self._close()

    def _on_generate_hwid(self) -> None:
        self._g.hwid = uuid.uuid4().hex[:16]


class _ServerPanel:
    """Панель серверов поверх меню или диалога: поиск, заголовок подписки (число серверов, свернуть), под ним её
    серверы с флагом и пингом."""

    def __init__(self, win: MainWindow) -> None:
        self._win = win
        self._g = win.ui.Dialogs
        self._pick: Callable[[Server], None] | None = None
        self._rows: list[Server | str | None] = []    # сервер строки, id подписки заголовка, _ALL или None (подпись)
        self._folded: set[str] = set()                # свёрнутые подписки (до выхода из приложения)
        self._marks: dict[tuple[str, str], dict] = {}  # (подписка, id сервера) → поля его строки
        self._quick: Group | None = None              # выбор сервера этой автогруппы
        self._merge = False                           # плашка о слиянии с автогруппой сервера
        self._wide = False                            # быстрые сменились списком по подпискам
        win.bind(self._g, server_edited=self._on_edited, server_pick=self._on_pick)

    def open(self, marks: dict[tuple[str, str], dict], on_pick: Callable[[Server], None],
             quick: Group | None = None, merge: bool = False) -> None:
        """marks — поля строк отдельных серверов; quick — сначала быстрые для автогруппы. Высота панели — по
        списку без поиска."""
        self._marks, self._pick = marks, on_pick
        self._quick, self._merge, self._wide = quick, merge, False
        self._g.server_search = ""
        self._g.server_warn = ""
        if height := self._show():
            self._g.server_height = height
            self._g.server_panel = True

    def close(self) -> None:
        self._g.server_panel = False
        self._g.server_warn = ""

    def _show(self) -> int:
        """Строки по поиску (имя, код страны, подписка); возвращает их высоту (0 — серверов нет).
        При поиске подписки развёрнуты: свёрнутая спрятала бы найденное; у автогруппы — без заголовков."""
        ctrl, store = self._win.ctrl, self._win.ctrl.store
        q = self._g.server_search.strip().lower()
        rows: list[dict] = []
        self._rows = []

        def add(entry: Server | str | None, row: dict) -> None:
            self._rows.append(entry)
            rows.append(row)

        quick = self._quick and not self._wide and not q
        if quick:
            self._quick_rows(add)
        for sid in [] if quick else store.sources():
            servers = store.servers.get(sid, [])
            whole = q in source_title(ctrl, sid).lower()
            found = [s for s in servers if whole or q in s.name.lower() or q == split_flag(s.name)[0].lower()]
            if not found:
                continue
            folded = not q and sid in self._folded
            if not (self._quick and q):
                add(sid, _target_row(kind="head", title=source_title(ctrl, sid), collapsed=folded, disabled=bool(q),
                                     right=f"{len(found)} / {len(servers)}" if q else str(len(servers))))
            for srv in [] if folded else found:
                add(srv, _server_item(ctrl, srv) | self._marks.get((srv.source, srv.id), {}) | self._auto_marks(srv))
        self._g.server_items = slint.ListModel(rows)
        return sum(map(_row_height, rows)) + (_WARN_H if any(r["warn"] for r in rows) else 0)

    def _quick_rows(self, add: Callable[[Server | str | None, dict], None]) -> None:
        """Текущий сервер автогруппы, _FAST_AUTO быстрых по пингу и «Все серверы»."""
        ctrl, store = self._win.ctrl, self._win.ctrl.store
        cur = store.resolve(self._quick)
        add(None, _target_row(kind="label", title=T.target.quick))
        if cur:
            add(cur, _server_item(ctrl, cur, T.target.current.format(sub=source_title(ctrl, cur.source)), current=True))
        for srv in _fastest(ctrl, _FAST_AUTO, lambda s: s is cur):
            other = store.auto_group(srv)
            detail = T.target.auto_detail.format(sub=source_title(ctrl, srv.source), port=other.port,
                                                 apps=", ".join(rule_title(r) for r in store.rules_of(other))) \
                if other else source_title(ctrl, srv.source)
            add(srv, _server_item(ctrl, srv, detail) | self._auto_marks(srv))
        add(_ALL, _target_row(kind="more", title=T.target.all_servers))

    def _auto_marks(self, srv: Server) -> dict:
        """Выбор сервера автогруппы: текущий отмечен; у сервера другой автогруппы — плашка о слиянии."""
        store, g = self._win.ctrl.store, self._quick
        if not g:
            return {}
        if store.resolve(g) is srv:
            return {"current": True}
        other = store.auto_group(srv)
        if not (self._merge and other):
            return {}
        return {"warn": T.target.merge.format(server=split_flag(srv.name)[1] or srv.name, port=other.port,
                                              current=g.port)}

    def _on_edited(self, _text: str) -> None:
        self._show()

    def _on_pick(self, index: int) -> None:
        """Сервер — выбор; заголовок подписки — свернуть или развернуть её (высота панели — по новому списку)."""
        if not 0 <= index < len(self._rows) or (row := self._rows[index]) is None:
            return
        if row == _ALL:
            self._wide = True
            self._g.server_height = self._show()
            return
        if isinstance(row, str):
            self._folded ^= {row}
            self._g.server_height = self._show()
            return
        self.close()
        if self._pick:
            self._pick(row)


class _AppPicker:
    """Список запущенных приложений с поиском."""

    def __init__(self, win: MainWindow) -> None:
        self._g = win.ui.Dialogs
        self._pick: Callable[[str], None] | None = None
        self._procs: list[tuple[str, str]] = []  # (имя, путь)
        self._shown: list[tuple[str, str]] = []
        win.bind(self._g, picker_edited=self._on_edited, picker_pick=self._on_pick)

    def open(self, on_pick: Callable[[str], None]) -> None:
        """on_pick получает имя exe."""
        self._pick = on_pick
        found: dict[str, tuple[str, str]] = {}  # имя в нижнем регистре → (имя, путь)
        for name, path in winapi.processes():
            if name and (name.lower() not in found or path and not found[name.lower()][1]):
                found[name.lower()] = (name, path)
        self._procs = sorted(found.values(), key=lambda x: x[0].lower())
        self._g.picker_search = ""
        self._show()
        self._g.picker = True

    def _show(self) -> None:
        q = self._g.picker_search.strip().lower()
        self._shown = [p for p in self._procs if q in p[0].lower() or q in p[1].lower()]
        self._g.picker_items = slint.ListModel([{"name": n, "path": p} for n, p in self._shown])

    def _on_edited(self, _text: str) -> None:
        self._show()

    def _on_pick(self, index: int) -> None:
        self._g.picker = False
        if self._pick and 0 <= index < len(self._shown):
            self._pick(self._shown[index][0])
