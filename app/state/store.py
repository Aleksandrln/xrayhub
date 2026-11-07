"""Состояние приложения: настройки, подписки и серверы, группы, правила маршрутизации, вид окна. Хранится в JSON."""
from __future__ import annotations

import json
import os
import sys
import threading
from dataclasses import asdict
from pathlib import Path
from typing import NamedTuple

from common.parser.models import Server
from .catalog import MANUAL, Catalog
from .groups import GroupList
from .models import Group, Rule, Settings, Subscription, View
from .rules import RuleList, app_name

# Формат state.json; при загрузке не проверяется — переводов из старых форматов нет.
_VERSION = 4


def _app_dir() -> Path:
    if sys.platform == "win32":
        if getattr(sys, 'frozen', False):
            # Запущено из PyInstaller
            base_dir = Path(sys.executable).parent
        else:
            base_dir = Path(os.getcwd())
    else:
        base_dir = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base_dir / "xray_config"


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


def _parse(d: dict) -> _State:
    servers = {k: [Server.from_dict(s) for s in v] for k, v in d.get("servers", {}).items()}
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
    )


class Store:
    """Коллекции состояния и файл. Операции над одной коллекцией — у неё (Catalog, GroupList, RuleList), здесь —
    те, что затрагивают несколько."""

    def __init__(self, root: Path | None = None) -> None:
        """root — каталог состояния; создаётся здесь. Не создать (нет прав) — сообщит save."""
        root = root or _app_dir()
        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        self.path = root / "state.json"
        self.singbox_config = root / "sing-box" / "config.json"  # пишет Tun; рядом cache.db и rules/ (sing-box)
        self.log = root / "xrayhub.log"  # пишет applog
        self.settings = Settings()
        self.catalog = Catalog()
        self.groups = GroupList()
        self.rules = RuleList()
        self.collapsed: set[str] = set()   # свёрнутые разделы списка: id подписки или «группировка:ключ»
        self.selected = ""                 # id выбранной обычной группы: клик по серверу ставит его в неё
        self.view = View()
        self.apps: dict[str, str] = {}     # известные приложения: имя exe в нижнем регистре → путь, "" — неизвестен
        self._save_lock = threading.Lock()

    def load(self) -> None:
        if self.path.exists():
            (self.settings, self.catalog, self.groups, self.rules, self.collapsed,
             self.selected, self.view, self.apps) = _parse(json.loads(self.path.read_text("utf-8")))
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
                "servers": {k: [s.to_dict() for s in v] for k, v in list(self.catalog.servers.items())},
                "groups": [asdict(g) for g in list(self.groups)],
                "rules": [asdict(r) for r in list(self.rules)],
                "others": asdict(self.rules.others),
                "collapsed": sorted(self.collapsed),
                "selected": self.selected,
                "view": asdict(self.view),
                "apps": dict(self.apps),
            }
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
            tmp.replace(self.path)

    def remember_apps(self, *processes: str) -> None:
        """Приложения правил и processes (имена exe или пути) — в известные; путь запоминается, если он указан."""
        for p in [p for r in self.rules for p in r.processes] + list(processes):
            name = app_name(p)
            path = p if p.lower() != name else ""
            if path or name not in self.apps:
                self.apps[name] = path

    def selected_group(self) -> Group | None:
        """Выбранная обычная группа или None. Автогруппы не выбираются."""
        g = self.groups.get(self.selected)
        return g if g and not g.auto else None

    def auto_group(self, server: Server) -> Group | None:
        """Автогруппа сервера: на сервер — не больше одной."""
        return next(iter(self.auto_groups_of(server)), None)

    def auto_groups_of(self, server: Server) -> list[Group]:
        """Автогруппы сервера: больше одной бывает только посреди отмены, которая их сливает."""
        return [g for g in self.groups.auto() if g.pinned
                and (g.pinned[0].sub_id, g.pinned[0].server_id) == (server.source, server.id)]

    def set_servers(self, sub_id: str, servers: list[Server]) -> None:
        """Новый список серверов источника (Catalog.set_servers); ссылки групп — на него (Catalog.relink)."""
        self.catalog.set_servers(sub_id, servers)
        for g in list(self.groups):
            self.catalog.relink(g)

    def remove_subscription(self, sub_id: str) -> None:
        """Серверы подписки уходят из групп; автогруппы на них удаляются, правила остаются без группы."""
        self.catalog.subscriptions = [s for s in self.catalog.subscriptions if s.id != sub_id]
        self.catalog.servers.pop(sub_id, None)
        self.collapsed.discard(sub_id)
        for g in list(self.groups):
            if g.auto and any(r.sub_id == sub_id for r in g.pinned):
                self.remove_group(g.id)
                continue
            for r in [r for r in g.refs if r.sub_id == sub_id]:
                g.drop(r)

    def remove_group(self, group_id: str) -> None:
        self.groups.delete(group_id)
        self.collapsed.discard(f"group:{group_id}")

    def drop_empty_autos(self) -> None:
        """Автогруппа без приложений и «Все остальные» удаляется, её порт освобождается."""
        for g in self.groups.auto():
            if not self.rules.of(g):
                self.remove_group(g.id)
