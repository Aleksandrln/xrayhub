"""Состояние приложения: подписки, серверы, группы, правила маршрутизации, настройки. Хранится в JSON."""
from __future__ import annotations

import json
import os
import sys
import threading
from dataclasses import asdict, fields, replace
from pathlib import Path

from common.parser.models import Server
from .models import GROUP, Group, Ref, Rule, Settings, Subscription, View

MANUAL = "manual"
# Формат state.json. Файл предыдущей версии переводится в текущую (_migrate), остальных — из него читаются
# только настройки.
_VERSION = 2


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


def _known[D](cls: type[D], d: dict) -> D:
    """Dataclass из словаря без незнакомых полей: новые поля получают значения по умолчанию, без новой версии."""
    names = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in d.items() if k in names})


def _load_group(d: dict) -> Group:
    free = d.get("free")
    return _known(Group, d | {"pinned": [Ref(**r) for r in d.get("pinned", [])],
                              "free": Ref(**free) if free else None})


class Store:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or _app_dir() / "state.json"
        self.settings = Settings()
        self.subscriptions: list[Subscription] = []
        self.servers: dict[str, list[Server]] = {MANUAL: []}
        self.groups: list[Group] = []
        self.rules: list[Rule] = []        # порядок значим: первое совпадение
        self.collapsed: set[str] = set()   # свёрнутые разделы списка: id подписки или «группировка:ключ»
        self.selected = ""                 # id выбранной обычной группы: клик по серверу ставит его в неё
        self.view = View()
        self.backup: Path | None = None    # куда сохранён файл другой версии формата
        self._save_lock = threading.Lock()

    def load(self) -> None:
        """Файл другой версии формата копируется в state.json.bak; предыдущая версия переводится в текущую,
        из остальных берутся только настройки."""
        if not self.path.exists():
            return
        d = json.loads(self.path.read_text("utf-8"))
        self.settings = _known(Settings, d.get("settings", {}))
        version = d.get("version")
        if version != _VERSION:
            backup = self.path.with_name(self.path.name + ".bak")
            backup.write_bytes(self.path.read_bytes())
            if version != _VERSION - 1:
                self.backup = backup
                return
        self._from_json(d, migrate=version != _VERSION)

    def _from_json(self, d: dict, migrate: bool) -> None:
        """Всё, кроме настроек; migrate — группы предыдущей версии формата."""
        self.subscriptions = [Subscription(**s) for s in d.get("subscriptions", [])]
        self.servers = {k: [Server.from_dict(s) for s in v] for k, v in d.get("servers", {}).items()}
        self.servers.setdefault(MANUAL, [])
        self.groups = [self._migrate(g) if migrate else _load_group(g) for g in d.get("groups", [])]
        self.rules = [Rule(**r) for r in d.get("rules", [])]
        self.collapsed = set(d.get("collapsed", []))
        self.selected = d.get("selected", "")
        self.view = _known(View, d.get("view", {}))

    def _migrate(self, d: dict) -> Group:
        """Группа версии 1 (участники: подписка целиком или один сервер): отдельные серверы — закреплённые,
        рабочий сервер из подписки-участника — свободный, остальные серверы такой подписки в группу не входят."""
        pinned = [self._ref(m["sub_id"], m["server_id"], m.get("server_name", ""))
                  for m in d.get("members", []) if m.get("server_id")]
        wid, wname = d.get("server_id", ""), d.get("server_name", "")
        g = Group(d["name"], pinned, port=d.get("port", 0), enabled=d.get("enabled", False), id=d["id"])
        if working := next((r for r in pinned if r.server_id == wid or not wid and r.name == wname), None):
            g.working = working.server_id
        elif wid or wname:
            whole = [m["sub_id"] for m in d.get("members", []) if not m.get("server_id")]
            sub = next((sid for sid in whole for s in self.servers.get(sid, []) if s.id == wid), None) \
                or next((sid for sid in whole for s in self.servers.get(sid, []) if s.name == wname), None) \
                or next(iter(whole), None)
            if sub:
                g.free = self._ref(sub, wid, wname)
                g.working = g.free.server_id
        return g

    def _ref(self, sub_id: str, server_id: str, name: str) -> Ref:
        srv = self._find(Ref(sub_id, server_id, "", name))
        return self.ref(srv) if srv else Ref(sub_id, server_id, "", name)

    def save(self) -> None:
        """Вызывается из GUI и из фоновых загрузок подписок. Запись под блокировкой: общий .tmp без неё
        подменялся бы посреди чужой записи."""
        with self._save_lock:
            text = json.dumps(self._to_json(), ensure_ascii=False, indent=1)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(text, "utf-8")
            tmp.replace(self.path)

    def _to_json(self) -> dict:
        """Снимок состояния. Коллекции сначала копируются целиком (list/dict/sorted — одна операция под GIL):
        обход живого dict или set, который меняет другой поток, падает."""
        return {
            "version": _VERSION,
            "settings": asdict(self.settings),
            "subscriptions": [asdict(s) for s in list(self.subscriptions)],
            "servers": {k: [s.to_dict() for s in v] for k, v in list(self.servers.items())},
            "groups": [asdict(g) for g in list(self.groups)],
            "rules": [asdict(r) for r in list(self.rules)],
            "collapsed": sorted(self.collapsed),
            "selected": self.selected,
            "view": asdict(self.view),
        }

    # --- выборки ---

    def sources(self) -> list[str]:
        """sub_id источников серверов в порядке отображения; MANUAL — в конце, если не пусто."""
        out = [s.id for s in self.subscriptions]
        if self.servers.get(MANUAL):
            out.append(MANUAL)
        return out

    def subscription(self, sub_id: str) -> Subscription | None:
        return next((s for s in self.subscriptions if s.id == sub_id), None)

    def group(self, group_id: str) -> Group | None:
        return next((g for g in self.groups if g.id == group_id), None)

    def manual_groups(self) -> list[Group]:
        return [g for g in self.groups if not g.auto]

    def auto_groups(self) -> list[Group]:
        return [g for g in self.groups if g.auto]

    def selected_group(self) -> Group | None:
        """Выбранная обычная группа или None. Автогруппы не выбираются."""
        g = self.group(self.selected)
        return g if g and not g.auto else None

    def auto_group(self, server: Server) -> Group | None:
        """Автогруппа сервера: на сервер — не больше одной."""
        return next(iter(self.auto_groups_of(server)), None)

    def auto_groups_of(self, server: Server) -> list[Group]:
        """Автогруппы сервера: больше одной бывает только посреди отмены, которая их сливает."""
        return [g for g in self.auto_groups() if g.pinned and (s := self.find(g.pinned[0]))
                and (s.source, s.id) == (server.source, server.id)]

    def rules_of(self, g: Group) -> list[Rule]:
        """Правила (приложения), которые отправляют трафик в группу."""
        return [r for r in self.rules if r.action == GROUP and r.group_id == g.id]

    def unique_name(self, name: str) -> str:
        names = {g.name for g in self.manual_groups()}
        base, i = name, 2
        while name in names:
            name, i = f"{base} ({i})", i + 1
        return name

    @staticmethod
    def ref(server: Server) -> Ref:
        return Ref(server.source, server.id, server.key, server.name)

    def _find(self, ref: Ref) -> Server | None:
        """Сервер ссылки: по id, по ключу (если он у одного сервера подписки), по имени."""
        lst = self.servers.get(ref.sub_id, [])
        if found := next((s for s in lst if s.id == ref.server_id), None):
            return found
        same = [s for s in lst if ref.key and s.key == ref.key]
        return same[0] if len(same) == 1 else next((s for s in lst if s.name == ref.name), None)

    def find(self, ref: Ref) -> Server | None:
        """Сервер ссылки; найденный не по id обновляет ссылку. Рабочий сервер группы — по id ссылки, поэтому
        ссылки групп обновляет locate."""
        found = self._find(ref)
        if found:
            ref.server_id, ref.key, ref.name = found.id, found.key, found.name
        return found

    def locate(self, g: Group) -> dict[str, Server]:
        """id ссылки → сервер для найденных ссылок группы; рабочий следует за своей ссылкой."""
        out = {}
        for r in g.refs:
            old = r.server_id
            if srv := self.find(r):
                out[srv.id] = srv
                if g.working == old:
                    g.working = srv.id
        return out

    def servers_of(self, g: Group) -> list[Server]:
        """Найденные серверы группы: закреплённые, затем свободный."""
        return list(self.locate(g).values())

    def resolve(self, g: Group) -> Server | None:
        """Рабочий сервер группы; None — не выбран или его больше нет в подписке."""
        return self.locate(g).get(g.working) if g.working else None

    def ref_of(self, g: Group, server: Server) -> Ref | None:
        """Ссылка группы на этот сервер."""
        self.locate(g)
        return next((r for r in g.refs if r.server_id == server.id and r.sub_id == server.source), None)

    def rule(self, rule_id: str) -> Rule | None:
        return next((r for r in self.rules if r.id == rule_id), None)

    def set_servers(self, sub_id: str, servers: list[Server]) -> None:
        for s in servers:
            s.source = sub_id
        self.servers[sub_id] = servers

    def remove_subscription(self, sub_id: str) -> None:
        """Серверы подписки уходят из групп; автогруппы на них удаляются, правила остаются без группы."""
        self.subscriptions = [s for s in self.subscriptions if s.id != sub_id]
        self.servers.pop(sub_id, None)
        self.collapsed.discard(sub_id)
        for g in list(self.groups):
            if g.auto and any(r.sub_id == sub_id for r in g.pinned):
                self.remove_group(g.id)
                continue
            for r in [r for r in g.refs if r.sub_id == sub_id]:
                self.drop_ref(g, r)

    def drop_ref(self, g: Group, ref: Ref) -> None:
        """Убрать сервер из группы; ушёл рабочий — рабочим становится первый закреплённый, иначе свободный."""
        if ref is g.free:
            g.free = None
        else:
            g.pinned = [r for r in g.pinned if r is not ref]
        if g.working == ref.server_id:
            g.working = next((r.server_id for r in g.refs), "")
        if not g.working:
            g.enabled = False

    def remove_group(self, group_id: str) -> None:
        self.groups = [g for g in self.groups if g.id != group_id]
        self.collapsed.discard(f"group:{group_id}")

    # --- правила ---

    def put_rule(self, rule: Rule) -> None:
        """Новое правило — в конец списка, существующее (тот же id) заменяется на месте."""
        i = next((i for i, r in enumerate(self.rules) if r.id == rule.id), None)
        if i is None:
            self.rules.append(rule)
        else:
            self.rules[i] = rule

    def duplicate_rule(self, rule_id: str) -> Rule | None:
        """Копия с новым id сразу после исходного; списки копируются, чтобы правка копии не меняла исходное."""
        r = self.rule(rule_id)
        if not r:
            return None
        copy = replace(r, id=Rule().id, processes=list(r.processes), domains=list(r.domains),
                       ip_cidr=list(r.ip_cidr), ports=list(r.ports))
        self.rules.insert(self.rules.index(r) + 1, copy)
        return copy

    def move_rule(self, rule_id: str, delta: int) -> bool:
        """Сдвинуть правило на delta позиций в пределах списка. False — ничего не изменилось."""
        r = self.rule(rule_id)
        if not r:
            return False
        i = self.rules.index(r)
        j = max(0, min(len(self.rules) - 1, i + delta))
        if i != j:
            self.rules.insert(j, self.rules.pop(i))
        return i != j

    def remove_rule(self, rule_id: str) -> None:
        self.rules = [r for r in self.rules if r.id != rule_id]
