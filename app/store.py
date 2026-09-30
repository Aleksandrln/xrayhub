"""Состояние приложения: подписки, серверы, привязки портов, правила маршрутизации, настройки. Хранится в JSON."""
from __future__ import annotations

import json
import os
import sys
import threading
from dataclasses import asdict, fields, replace
from pathlib import Path

from common.parser.models import Server
from .models import Binding, Rule, Settings, Subscription

MANUAL = "manual"


def _app_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "XrayHub"


class Store:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or _app_dir() / "state.json"
        self.settings = Settings()
        self.subscriptions: list[Subscription] = []
        self.servers: dict[str, list[Server]] = {MANUAL: []}
        self.bindings: list[Binding] = []
        self.rules: list[Rule] = []        # порядок значим: первое совпадение
        self.collapsed: set[str] = set()   # sub_id свёрнутых групп
        self._save_lock = threading.Lock()

    def load(self) -> None:
        if not self.path.exists():
            return
        d = json.loads(self.path.read_text("utf-8"))
        known = {f.name for f in fields(Settings)}
        self.settings = Settings(**{k: v for k, v in d.get("settings", {}).items() if k in known})
        self.subscriptions = [Subscription(**s) for s in d.get("subscriptions", [])]
        self.servers = {k: [Server.from_dict(s) for s in v] for k, v in d.get("servers", {}).items()}
        self.servers.setdefault(MANUAL, [])
        self.bindings = [Binding(**b) for b in d.get("bindings", [])]
        self.rules = [Rule(**r) for r in d.get("rules", [])]
        self.collapsed = set(d.get("collapsed", []))

    def save(self) -> None:
        """Вызывается из GUI и из фоновых загрузок подписок. Запись под блокировкой: общий .tmp без неё
        подменялся бы посреди чужой записи. Коллекции сначала копируются целиком (list/dict/sorted — одна
        операция под GIL): обход живого dict или set, который меняет другой поток, падает."""
        with self._save_lock:
            data = {
                "settings": asdict(self.settings),
                "subscriptions": [asdict(s) for s in list(self.subscriptions)],
                "servers": {k: [s.to_dict() for s in v] for k, v in list(self.servers.items())},
                "bindings": [asdict(b) for b in list(self.bindings)],
                "rules": [asdict(r) for r in list(self.rules)],
                "collapsed": sorted(self.collapsed),
            }
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
            tmp.replace(self.path)

    # --- выборки ---

    def groups(self) -> list[str]:
        """sub_id групп в порядке отображения; MANUAL — в конце, если не пусто."""
        out = [s.id for s in self.subscriptions]
        if self.servers.get(MANUAL):
            out.append(MANUAL)
        return out

    def subscription(self, sub_id: str) -> Subscription | None:
        return next((s for s in self.subscriptions if s.id == sub_id), None)

    def resolve(self, b: Binding) -> Server | None:
        lst = self.servers.get(b.sub_id, [])
        found = next((s for s in lst if s.id == b.server_id), None) \
            or next((s for s in lst if s.name == b.server_name), None)
        if found and found.id != b.server_id:
            b.server_id = found.id
        return found

    def bindings_of(self, sub_id: str) -> list[Binding]:
        return sorted((b for b in self.bindings if b.sub_id == sub_id), key=lambda b: b.port)

    def binding(self, binding_id: str) -> Binding | None:
        return next((b for b in self.bindings if b.id == binding_id), None)

    def rule(self, rule_id: str) -> Rule | None:
        return next((r for r in self.rules if r.id == rule_id), None)

    def next_port(self) -> int:
        used = {b.port for b in self.bindings}
        p = self.settings.first_port
        while p in used:
            p += 1
        return p

    def set_servers(self, sub_id: str, servers: list[Server]) -> None:
        for s in servers:
            s.source = sub_id
        self.servers[sub_id] = servers

    def remove_subscription(self, sub_id: str) -> None:
        self.subscriptions = [s for s in self.subscriptions if s.id != sub_id]
        self.servers.pop(sub_id, None)
        self.bindings = [b for b in self.bindings if b.sub_id != sub_id]
        self.collapsed.discard(sub_id)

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
