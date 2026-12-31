"""Состояние приложения: настройки, подписки и серверы, группы, правила маршрутизации, вид окна. Хранится в JSON."""
from __future__ import annotations

import json
import os
import sys
import threading
from dataclasses import asdict
from pathlib import Path, PureWindowsPath
from typing import NamedTuple

from common.parser.models import Server
from .catalog import MANUAL, Catalog
from .groups import GroupList
from .models import GROUP, Group, Rule, Settings, Subscription, View
from .rules import RuleList, is_place
from .upgrade import upgrade_server

# Формат state.json; при загрузке не проверяется: переводы (upgrade.py) узнают прежний вид по самим данным.
_VERSION = 1


def _app_dir() -> Path:
    """Каталог состояния: Windows — рядом с exe сборки (PyInstaller) или в текущем каталоге, иначе —
    $XDG_CONFIG_HOME."""
    if sys.platform != "win32":
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    elif getattr(sys, "frozen", False):
        base = Path(sys.executable).parent
    else:
        base = Path.cwd()
    return base / "xray_config"


class _State(NamedTuple):
    """Содержимое state.json; Store.load распаковывает его в поля в этом порядке."""
    settings: Settings
    catalog: Catalog
    groups: GroupList
    rules: RuleList
    collapsed: set[str]
    selected: str
    view: View
    apps: dict[str, str]
    update_checked: float


def _parse(d: dict) -> _State:
    servers = {k: [Server.from_dict(upgrade_server(s)) for s in v] for k, v in d.get("servers", {}).items()}
    servers.setdefault(MANUAL, [])
    return _State(
        settings=Settings.from_dict(d.get("settings", {})),
        catalog=Catalog([Subscription.from_dict(s) for s in d.get("subscriptions", [])], servers),
        groups=GroupList(Group.from_dict(g) for g in d.get("groups", [])),
        rules=RuleList((Rule.from_dict(r) for r in d.get("rules", [])),
                       Rule.from_dict(d["others"]) if "others" in d else None),
        collapsed=set(d.get("collapsed", [])),
        selected=d.get("selected", ""),
        view=View.from_dict(d.get("view", {})),
        apps=dict(d.get("apps", {})),
        update_checked=float(d.get("update_checked", 0)),
    )


class Store:
    """Коллекции состояния и файл. Операции над одной коллекцией — у неё (Catalog, GroupList, RuleList), здесь —
    те, что затрагивают несколько."""

    def __init__(self, root: Path | None = None) -> None:
        """root — каталог состояния; создаётся здесь. Не создать (нет прав) — сообщит save."""
        root = root or _app_dir()
        # Каталог программы: Windows — родитель каталога состояния (у exe), рядом log\; иначе — сам каталог
        # состояния с логом: его родитель там общий ~/.config.
        self.home = root.parent if sys.platform == "win32" else root
        logs = self.home / "log" if sys.platform == "win32" else root
        try:
            root.mkdir(parents=True, exist_ok=True)
            logs.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        self.path = root / "state.json"
        self.singbox_config = root / "sing-box" / "config.json"  # пишет Router; рядом cache.db (sing-box)
        self.log = logs / "xrayhub.log"  # пишет applog
        self.settings = Settings()
        self.catalog = Catalog()
        self.groups = GroupList()
        self.rules = RuleList()
        self.collapsed: set[str] = set()   # свёрнутые разделы списка: id подписки или «группировка:ключ»
        self.selected = ""                 # id выбранной группы: клик по серверу ставит его в неё
        self.view = View()
        self.apps: dict[str, str] = {}     # известные приложения: имя exe в нижнем регистре → путь, "" — неизвестен
        self.update_checked = 0.0          # время (time.time) последней удачной проверки обновлений
        self._save_lock = threading.Lock()

    def load(self) -> None:
        if self.path.exists():
            (self.settings, self.catalog, self.groups, self.rules, self.collapsed,
             self.selected, self.view, self.apps, self.update_checked) = _parse(json.loads(self.path.read_text("utf-8")))
        self.remember_apps()

    def save(self) -> None:
        """Вызывается из GUI и из фоновых загрузок подписок. Запись под блокировкой: общий .tmp без неё
        подменялся бы посреди чужой записи. Коллекции сначала копируются целиком (list/dict/sorted — одна
        операция под GIL): обход живого dict или set, который меняет другой поток, падает."""
        with self._save_lock:
            data = {
                "version": _VERSION,
                "settings": asdict(self.settings),
                "subscriptions": [asdict(s) for s in list(self.catalog.subscriptions)],
                "servers": {k: [s.to_dict() for s in v] for k, v in self.catalog.server_lists().items()},
                "groups": [asdict(g) for g in list(self.groups)],
                "rules": [asdict(r) for r in list(self.rules)],
                "others": asdict(self.rules.others),
                "collapsed": sorted(self.collapsed),
                "selected": self.selected,
                "view": asdict(self.view),
                "apps": dict(self.apps),
                "update_checked": self.update_checked,
            }
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
            tmp.replace(self.path)

    def remember_apps(self, *processes: str) -> None:
        """Приложения правил и processes (имена exe или пути) — в известные; путь запоминается, если он указан.
        Папки пропускаются: это не программа, значка у неё нет."""
        for p in [p for r in self.rules for p in r.processes if not is_place(p)] + list(processes):
            name = PureWindowsPath(p).name.lower()
            path = p if p.lower() != name else ""
            if path or name not in self.apps:
                self.apps[name] = path

    def rule_on(self, r: Rule) -> bool:
        """Правило действует: включено и его группа не выключена. Правило выключенной группы пропускается, как
        выключенное; группы нет — действует (Settings.on_port_down)."""
        g = self.groups.get(r.group_id) if r.action == GROUP else None
        return r.enabled and (g is None or g.enabled)

    def selected_group(self) -> Group | None:
        """Выбранная группа или None."""
        return self.groups.get(self.selected)

    def server_group(self, server: Server) -> Group | None:
        """Группа, в которой только этот сервер, включённая — первой: «Через» → сервер переводит приложение в неё."""
        found = [g for g in self.groups if len(refs := g.refs) == 1
                 and (refs[0].sub_id, refs[0].server_id) == (server.source, server.id)]
        return next((g for g in found if g.enabled), found[0] if found else None)

    def set_servers(self, sub_id: str, servers: list[Server]) -> list[Server]:
        """Новый список серверов источника (Catalog.set_servers); ссылки групп — на него (Catalog.relink). Рабочие
        серверы групп, которых в нём нет, остаются; возвращает те, что пропали сейчас."""
        gone = self.catalog.set_servers(sub_id, servers, {g.working for g in list(self.groups) if g.working})
        self._relink()
        return gone

    def add_manual(self, servers: list[Server]) -> None:
        """Серверы без подписки (Catalog.add_manual); ссылки групп — и на них."""
        self.catalog.add_manual(servers)
        self._relink()

    def _relink(self) -> None:
        for g in list(self.groups):
            self.catalog.relink(g)

    def remove_subscription(self, sub_id: str) -> None:
        """Серверы подписки уходят из групп."""
        self.catalog.subscriptions = [s for s in self.catalog.subscriptions if s.id != sub_id]
        self.catalog.remove_servers(sub_id)
        self.collapsed.discard(sub_id)
        for g in self.groups:
            for r in [r for r in g.refs if r.sub_id == sub_id]:
                g.drop(r)

    def remove_group(self, group_id: str) -> None:
        self.groups.delete(group_id)

    def drop_unused(self) -> None:
        """Группа с auto_port, на которую не ссылается ни одно правило (и «Все остальные»), удаляется."""
        for g in list(self.groups):
            if g.auto_port and not self.rules.of(g):
                self.remove_group(g.id)
