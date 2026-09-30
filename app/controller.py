"""Логика приложения между хранилищем, ядром xray и GUI.

Все долгие операции (сеть, API xray, пинг) выполняются в фоновых потоках; GUI получает
события из self.events (queue) и сам вызывает методы контроллера из своего потока.
"""
from __future__ import annotations

import itertools
import queue
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from email.message import Message
from pathlib import Path

from common.fetch import fetch
from common.parser.models import Server
from common.parser.parse import parse_text, subscription_url
from common.runtime.xray import Xray
from engine import probe, xrayconf
from engine.core import State, XrayCore
from .models import CORE_SETTINGS, Binding, Settings, Subscription
from .store import MANUAL, Store


def _find_xray() -> str:
    exe = "xray.exe" if sys.platform == "win32" else "xray"
    here = Path(sys.argv[0]).resolve().parent
    for p in (here / exe, here / "core" / exe):
        if p.is_file():
            return str(p)
    return shutil.which(exe) or ""


def _parse_subscription(body: str, headers: Message) -> tuple[list[Server], list[str], str]:
    """Ответ панели → (серверы, ошибки разбора, отказ).

    Отказ — заголовок Remnawave, с которым панель вместо серверов отдаёт заглушки
    («Приложение не поддерживается»): x-hwid-not-supported (нет или не принят HWID),
    x-hwid-max-devices-reached (лимит устройств). Пусто — ответ настоящий.
    """
    refusal = next((h for h in ("x-hwid-max-devices-reached", "x-hwid-not-supported")
                    if headers.get(h, "").lower() == "true"), "")
    return *parse_text(body), refusal


class Controller:
    def __init__(self, store: Store) -> None:
        self.store = store
        self.events: queue.Queue[tuple] = queue.Queue()
        self.pings: dict[str, int | None] = {}        # server_id → мс (None — недоступен)
        self.port_errors: dict[int, str] = {}
        self.stats: dict[int, dict] = {}
        self.core_state = State.STOPPED
        self.core_detail = ""
        self._ops = ThreadPoolExecutor(1, thread_name_prefix="ops")      # всё, что меняет ядро — строго по очереди
        self._net = ThreadPoolExecutor(4, thread_name_prefix="net")      # подписки и пинг
        self._gen = itertools.count(1)
        # port → ((server_id, raw, listen), фрагмент): неизменённый порт отдаётся ядру тем же фрагментом
        self._applied: dict[int, tuple[tuple, xrayconf.Fragment]] = {}
        if not store.settings.xray_path:
            store.settings.xray_path = _find_xray()
        self.core = self._new_core()

    # --- вспомогательное ---

    def emit(self, *event) -> None:
        self.events.put(event)

    def _new_core(self) -> XrayCore:
        s = self.store.settings
        return XrayCore(s.xray_path, self._on_core, s.loglevel, s.probe_url)

    def _on_core(self, kind: str, data: dict) -> None:
        if kind == "state":
            self.core_state, self.core_detail = data["state"], data["detail"]
            self.emit("core")
        elif kind == "log":
            self.emit("log", data["line"])
        elif kind == "stats":
            self.stats = data["ports"]
            self.emit("stats", data.get("sys", {}))
        elif kind == "port":
            if data["ok"]:
                self.port_errors.pop(data["port"], None)
            else:
                self.port_errors[data["port"]] = data["error"]
            self.emit("bindings")

    def _submit(self, pool, fn, *args) -> None:
        def run():
            try:
                fn(*args)
            except Exception as e:  # noqa: BLE001 — ошибка показывается пользователю
                self.emit("error", f"{type(e).__name__}: {e}")
        pool.submit(run)

    def xray_ok(self) -> tuple[bool, str]:
        path = self.store.settings.xray_path
        if not path or not Path(path).is_file():
            return False, "Не найден xray.exe — укажите путь в настройках"
        try:
            return True, Xray(path).version()
        except RuntimeError as e:
            return False, str(e)

    def update_settings(self, new: Settings) -> None:
        """Сохранить настройки; изменения конфига ядра перезапускают его."""
        old, self.store.settings = self.store.settings, new
        self.store.save()
        self.emit("bindings")  # адрес прослушивания в карточках портов
        if any(getattr(old, f) != getattr(new, f) for f in CORE_SETTINGS):
            self.restart_core()

    # --- подписки ---

    def add_subscription(self, sub: Subscription) -> None:
        """Пустое имя заменяется доменом из URL."""
        if not sub.name:
            name = sub.url.split("/")[2] if "://" in sub.url else sub.url
            names = {s.name for s in self.store.subscriptions}
            base, i = name, 2
            while name in names:
                name, i = f"{base} ({i})", i + 1
            sub.name = name
        self.store.subscriptions.append(sub)
        self.store.servers[sub.id] = []
        self.store.save()
        self.emit("groups")
        self.refresh(sub.id)

    def update_subscription(self, sub: Subscription) -> None:
        """Заменить подписку с тем же id."""
        self.store.subscriptions = [sub if s.id == sub.id else s for s in self.store.subscriptions]
        self.store.save()
        self.emit("groups")
        self.refresh(sub.id)

    def remove_subscription(self, sub_id: str) -> None:
        self.store.remove_subscription(sub_id)
        self.store.save()
        self.emit("groups")
        self.emit("bindings")
        self.sync()

    def set_collapsed(self, sub_id: str, on: bool) -> None:
        (self.store.collapsed.add if on else self.store.collapsed.discard)(sub_id)
        self.store.save()

    def refresh(self, sub_id: str) -> None:
        sub = self.store.subscription(sub_id)
        if not sub:
            return
        self.emit("busy", sub_id, True)

        def work():
            try:
                servers, errors, refusal = fetch(sub.url, _parse_subscription, sub.headers)
            except OSError as e:
                self.emit("busy", sub_id, False)
                self.emit("error", f"{sub.name}: не удалось загрузить подписку: {e}")
                return
            if refusal:
                # Список серверов не трогаем: заглушки заменили бы рабочие серверы и привязки портов.
                self.emit("busy", sub_id, False)
                if refusal == "x-hwid-max-devices-reached":
                    why = "достигнут лимит устройств — удалите лишнее устройство в панели провайдера"
                elif sub.hwid:
                    # Панель может кэшировать ответ, полученный без HWID, на десятки секунд.
                    why = "панель не приняла HWID — повторите обновление через минуту"
                else:
                    why = "панель требует HWID — задайте его в настройках подписки"
                self.emit("error", f"{sub.name}: {why} (серверы не обновлены)")
                return
            self.store.set_servers(sub_id, servers)
            self.store.save()
            self.emit("busy", sub_id, False)
            self.emit("group", sub_id)
            if errors:
                self.emit("log", f"[{sub.name}] пропущено: " + "; ".join(errors[:5]))
            if servers:
                names = ", ".join(s.name for s in servers[:3]) + (" …" if len(servers) > 3 else "")
                self.emit("info", f"{sub.name}: серверов {len(servers)} — {names}")
            else:
                self.emit("error", f"{sub.name}: в подписке не найдено серверов")
            self.sync()
        self._submit(self._net, work)

    def refresh_all(self) -> None:
        for s in self.store.subscriptions:
            self.refresh(s.id)

    def add_manual(self, text: str) -> int:
        """Серверы из текста → «Ручные»; ссылки на подписки (https://…, happ://add/…) → подписки.
        Возвращает число добавленных серверов и подписок."""
        lines = text.splitlines()
        known = {s.url for s in self.store.subscriptions}
        urls = [u for u in dict.fromkeys(map(subscription_url, lines)) if u and u not in known]
        for url in urls:
            self.add_subscription(Subscription("", url))
        text = "\n".join(line for line in lines if not subscription_url(line))
        if not text.strip():
            return len(urls)
        servers, errors = parse_text(text)
        existing = {s.id for s in self.store.servers[MANUAL]}
        new = [s for s in servers if s.id not in existing]
        self.store.set_servers(MANUAL, self.store.servers[MANUAL] + new)
        self.store.save()
        self.emit("groups")
        if errors:
            self.emit("error", "Не распознано: " + "; ".join(errors[:3]))
        return len(new) + len(urls)

    def remove_manual_server(self, server_id: str) -> None:
        self.store.servers[MANUAL] = [s for s in self.store.servers[MANUAL] if s.id != server_id]
        self.store.save()
        self.emit("group", MANUAL)

    # --- порты ---

    def add_binding(self, sub_id: str, server: Server | None = None) -> Binding:
        lst = self.store.servers.get(sub_id) or []
        server = server or (lst[0] if lst else None)
        b = Binding(port=self.store.next_port(), sub_id=sub_id,
                    server_id=server.id if server else "", server_name=server.name if server else "",
                    enabled=server is not None)
        self.store.bindings.append(b)
        self.store.save()
        self.emit("bindings")
        self.sync()
        return b

    def assign(self, binding_id: str, server: Server) -> None:
        b = self.store.binding(binding_id)
        if not b:
            return
        b.server_id, b.server_name, b.enabled = server.id, server.name, True
        self.store.save()
        self.emit("bindings")
        self.sync()

    def set_enabled(self, binding_id: str, on: bool) -> None:
        b = self.store.binding(binding_id)
        if b:
            b.enabled = on
            self.store.save()
            self.emit("bindings")
            self.sync()

    def set_all(self, on: bool) -> None:
        for b in self.store.bindings:
            b.enabled = on and bool(b.server_id)
        self.store.save()
        self.emit("bindings")
        self.sync()

    def set_port(self, binding_id: str, port: int) -> str:
        """'' или текст ошибки."""
        if not 1 <= port <= 65535:
            return "порт должен быть от 1 до 65535"
        if any(x.port == port and x.id != binding_id for x in self.store.bindings):
            return f"порт {port} уже используется другой привязкой"
        b = self.store.binding(binding_id)
        if b:
            b.port = port
            self.store.save()
            self.emit("bindings")
            self.sync()
        return ""

    def remove_binding(self, binding_id: str) -> None:
        self.store.bindings = [b for b in self.store.bindings if b.id != binding_id]
        self.store.save()
        self.emit("bindings")
        self.sync()

    # --- ядро ---

    def sync(self) -> None:
        """Привести ядро к желаемому состоянию: включённые привязки → порты в xray."""
        self._submit(self._ops, self._sync)

    def _sync(self) -> None:
        listen = self.store.settings.listen
        want: dict[int, Server] = {}
        for b in self.store.bindings:
            srv = self.store.resolve(b) if b.enabled else None
            if srv:
                want[b.port] = srv

        if not want:
            if self.core_state != State.STOPPED:
                self.core.stop()
            self._applied.clear()
            self.core.apply({})
            self.port_errors.clear()
            self.emit("bindings")
            return

        ok, msg = self.xray_ok()
        if not ok:
            self.emit("error", msg)
            return

        for port in list(self.port_errors):
            if port not in want:
                del self.port_errors[port]
        applied = {}
        for port, srv in want.items():
            key = (srv.id, srv.raw, listen)
            if (prev := self._applied.get(port)) and prev[0] == key:
                applied[port] = prev
                continue
            try:
                applied[port] = key, xrayconf.fragment(srv, port, next(self._gen), listen)
            except (ValueError, KeyError, TypeError) as e:
                self.port_errors[port] = f"конфиг сервера не поддерживается: {e}"
        self._applied = applied
        self.core.apply({port: frag for port, (_, frag) in applied.items()})

        if self.core_state in (State.STOPPED,):
            self.core.start()
        self.emit("bindings")

    def restart_core(self) -> None:
        """Пересоздать ядро (после смены пути к xray, loglevel, адреса прослушивания)."""
        def work():
            self.core.stop()
            self._applied.clear()
            self.core = self._new_core()
            self._sync()
        self._submit(self._ops, work)

    # --- пинг ---

    def ping(self, servers: list[Server]) -> None:
        ok, msg = self.xray_ok()
        if not ok:
            self.emit("error", msg)
            return
        for s in servers:
            self.pings[s.id] = -1  # идёт проверка
            self.emit("ping", s.id)

        def done(sid, ms):
            self.pings[sid] = ms
            self.emit("ping", sid)
        self._submit(self._net, probe.ping_servers, self.store.settings.xray_path, servers, done,
                     self.store.settings.probe_url)

    def ping_binding(self, binding_id: str) -> None:
        b = self.store.binding(binding_id)
        srv = self.store.resolve(b) if b else None
        if not (b and srv and b.port in self._applied):
            return
        self.pings[srv.id] = -1
        self.emit("ping", srv.id)

        def work():
            self.pings[srv.id] = probe.delay_ms(b.port, self.store.settings.probe_url)
            self.emit("ping", srv.id)
        self._submit(self._net, work)

    def shutdown(self) -> None:
        self.store.save()
        self.core.stop()
        self._net.shutdown(wait=False, cancel_futures=True)
        self._ops.shutdown(wait=False, cancel_futures=True)
