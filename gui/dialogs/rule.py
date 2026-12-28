"""Диалог правила: приложений (exe из запущенных или файл, папка) или адресов и сетей (хосты, IP, порты);
действие — окно цели поверх (как «Через»); «Новая группа…» — группа с сервером из панели рядом и свободным
портом, создаётся включённой при сохранении."""
from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterable
from dataclasses import replace
from pathlib import PureWindowsPath
from typing import TYPE_CHECKING

from app.state.models import GROUP, Rule
from common.parser.models import Server
from app.state.rules import app_key, folder_path, is_folder, is_site
from engine.routing.plan import BLOCK, DIRECT
from common.texts import T
from gui.kit.flags import flag
from gui.kit.theme import split_flag
from gui.present import action_name, group_title, host_text, rule_target, rule_title
from gui.rows import rule_choice
from .picker import AppPicker

_NEW = "new"  # действие «Новая группа…»

if TYPE_CHECKING:
    from gui.window import MainWindow
    from .layer import Dialogs


def _split(text: str) -> list[str]:
    return [x for x in re.split(r"[\s,;]+", text) if x]


def _apps_title(procs: list[str]) -> str:
    """Имя новой группы по приложениям правила: имена exe без .exe и папок через запятую."""
    names = {}
    for p in procs:
        n = PureWindowsPath(p).name
        names.setdefault(n.lower().removesuffix(".exe"), n[:-4] if n.lower().endswith(".exe") else n)
    return ", ".join(n for n in names.values() if n)


def _proc_lines(text: str) -> list[str]:
    return [x.strip().strip('"') for x in text.splitlines() if x.strip().strip('"')]


def _unique(lines: Iterable[str]) -> list[str]:
    """Без повторов, регистр не важен; остаётся первая запись."""
    out: dict[str, str] = {}
    for x in lines:
        out.setdefault(x.lower(), x)
    return list(out.values())


def _folder_line(line: str) -> str:
    """Папка из поля — в виде для правила. Существующая — настоящим путём: программу из папки-ссылки (junction, subst)
    роутер видит под ним; разделитель на конце ей можно не писать. Прочие строки — как введены."""
    if os.path.isabs(line) and os.path.isdir(line):
        return folder_path(os.path.realpath(line))
    return folder_path(line) if is_folder(line) else line


class RuleDialog:
    def __init__(self, win: MainWindow, layer: Dialogs, picker: AppPicker) -> None:
        self._win = win
        self._g = win.ui.Dialogs
        self._layer = layer
        self._picker = picker
        self._site = False  # правило адресов и сетей, иначе приложений
        self._rule_id = ""  # правило в окне: его exe не считаются занятыми
        self._server: Server | None = None  # сервер новой группы
        self._choice = ("", "")  # (действие, id группы); "" — не выбрано
        win.bind(self._g, browse=self._on_browse, browse_folder=self._on_browse_folder, running=self._on_running,
                 procs_edited=self._on_procs_edited, action_pick=self._on_action_pick)

    def open(self, on_save: Callable[[Rule], None], rule: Rule | None = None, new: bool = False,
             site: bool = False) -> None:
        """new — rule не из списка, а заполненные поля нового правила; site — новое правило адресов и сетей (у rule
        с условиями вид — по ним)."""
        g, ctrl = self._g, self._win.ctrl
        r = rule or Rule()
        self._site = is_site(r) if r.processes or r.domains or r.ip_cidr or r.ports else site
        self._rule_id = r.id
        g.rule_site = self._site
        g.rule_name, g.procs = r.name, "\n".join(r.processes)
        g.domains = ", ".join(host_text(d) for d in r.domains)
        g.ip, g.ports = ", ".join(r.ip_cidr), ", ".join(map(str, r.ports))
        g.rule_tun, g.rule_ports = r.via_tun, r.via_ports
        g.rule_children, g.rule_over_parent = r.children, not r.obey
        self._server = None
        known = r.action in (DIRECT, BLOCK) or r.action == GROUP and ctrl.store.groups.get(r.group_id) is not None
        self._choose(rule_choice(r if known else None))
        self._on_procs_edited()
        edit = rule is not None and not new
        title = (T.rule_dialog.title_edit if edit else T.rule_dialog.title_site if self._site
                 else T.rule_dialog.title_app)
        self._layer.open("rule", title,
                         T.common.save if edit else T.common.add, lambda: self._on_ok(r, on_save))

    def _add_process(self, name: str) -> None:
        self._g.procs = "\n".join(_unique([*_proc_lines(self._g.procs), name]))
        self._on_procs_edited()

    def _taken(self) -> str:
        """По строке на введённый exe или папку, у которых уже есть другое правило: куда они идут сейчас или что
        правило выключено (RuleList.put перенесёт их в это правило, опустевшее удалит)."""
        ctrl = self._win.ctrl
        owners = ctrl.store.rules.owners()
        out = []
        for exe in dict.fromkeys(map(app_key, _proc_lines(self._g.procs))):
            if (r := owners.get(exe)) and r.id != self._rule_id:
                if len(r.processes) > 1:
                    text = T.rule_dialog.app_taken_rule if r.enabled else T.rule_dialog.app_taken_off_rule
                else:
                    text = T.rule_dialog.app_taken if r.enabled else T.rule_dialog.app_taken_off
                out.append(text.format(exe=exe, target=rule_target(ctrl, r)["target"], rule=rule_title(r)))
        return "\n".join(out)

    # --- обработчики ---

    def _on_ok(self, r: Rule, on_save: Callable[[Rule], None]) -> None:
        g = self._g
        action, group_id = self._choice
        if not action:
            self._layer.error(T.rule_dialog.no_action)
            return
        ports = [int(p) if p.isdigit() else p for p in _split(g.ports)]
        domains = [d.lower().removeprefix("*") for d in _split(g.domains)]
        site = self._site
        processes = [] if site else _unique(map(_folder_line, _proc_lines(g.procs)))
        rule = replace(r, name=g.rule_name.strip(), processes=processes,
                       domains=domains if site else [], ip_cidr=_split(g.ip) if site else [],
                       ports=ports if site else [], action=action, group_id=group_id,
                       via_tun=g.rule_tun or not site, via_ports=g.rule_ports and site,
                       children=g.rule_children, obey=not g.rule_over_parent)
        ctrl = self._win.ctrl
        if err := ctrl.rules.check(replace(rule, action=DIRECT) if action == _NEW else rule):
            self._layer.error(err)
            return
        if action == _NEW:
            name = rule.name or _apps_title(rule.processes)
            rule = replace(rule, action=GROUP, group_id=ctrl.groups.new(self._server, name, auto_port=True).id)
        self._layer.close()
        on_save(rule)

    def _choose(self, choice: tuple[str, str]) -> None:
        """Действие на кнопке: имя и порт группы, «Напрямую», «Блокировать», флаг и «Новая группа · сервер»."""
        self._choice = choice
        action, group_id = choice
        group = self._win.ctrl.store.groups.get(group_id) if action == GROUP else None
        srv = self._server if action == _NEW else None
        cc, name = split_flag(srv.name) if srv else ("", "")
        g = self._g
        g.action_text = (group_title(group) if group else T.rule_dialog.new_group.format(server=name or srv.name)
                         if srv else action_name(action) if action else "")
        g.action_port = f":{group.port}" if group and group.port else ""
        g.action_flag, g.action_has_flag = flag(cc), bool(cc)

    def _on_action_pick(self) -> None:
        g = self._g
        name = g.rule_name.strip() or ("" if self._site else _apps_title(_proc_lines(g.procs)))
        self._layer.target(T.target.title.format(app=name) if name else T.rule_dialog.action, self._choice,
                           self._on_action_group, self._on_new_server, self._on_action)

    def _on_action_group(self, group_id: str) -> None:
        self._choose((GROUP, group_id))

    def _on_action(self, action: str) -> None:
        self._choose((action, ""))

    def _on_new_server(self, server: Server) -> None:
        """Сервер из «Новая группа…» — сервер новой группы."""
        self._server = server
        self._choose((_NEW, ""))

    def _on_browse(self) -> None:
        self._win.pick_exe(T.rule_dialog.title_app, self._on_picked_exe)

    def _on_picked_exe(self, path: str) -> None:
        self._add_process(PureWindowsPath(path).name)

    def _on_browse_folder(self) -> None:
        self._win.pick_folder(T.rule_dialog.title_app, self._on_picked_folder)

    def _on_picked_folder(self, path: str) -> None:
        self._add_process(_folder_line(path))

    def _on_procs_edited(self) -> None:
        """Под полем — exe и папки, которые перейдут из других правил."""
        self._g.procs_note = "" if self._site else self._taken()

    def _on_running(self) -> None:
        self._picker.open(self._on_running_picked)

    def _on_running_picked(self, name: str) -> None:
        self._add_process(name)
