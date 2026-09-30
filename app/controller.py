"""Логика приложения между хранилищем, ядром xray и GUI.

Все долгие операции (сеть, API xray, пинг) выполняются в фоновых потоках; GUI получает
события из self.events (queue) и сам вызывает методы контроллера из своего потока.
"""
from __future__ import annotations

import itertools
import queue
import shutil
import socket
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from email.message import Message
from pathlib import Path

from common import winapi
from common.fetch import fetch
from common.parser.models import Server
from common.parser.parse import parse_text, subscription_url
from common.runtime.singbox import ClashError, SingBox
from common.runtime.xray import Xray
from engine import probe, singconf, xrayconf
from engine.core import State, XrayCore
from engine.router import Router
from engine.tunhost import RemoteRouter
from .models import CORE_SETTINGS, PORT, Binding, Rule, Settings, Subscription
from .store import MANUAL, Store

# Программы, которые сами перехватывают трафик (TUN, WFP) и конфликтуют с маршрутизацией.
_CONFLICTS = {"proxifier.exe": "Proxifier", "happ.exe": "Happ", "hiddify.exe": "Hiddify",
              "hiddifycli.exe": "Hiddify"}


def _spawn_helper(args: list[str]) -> bool:
    """Посредник sing-box — этот же run.pyw под pythonw (без консоли) с правами администратора."""
    exe = Path(sys.executable)
    if (pythonw := exe.with_name("pythonw.exe")).is_file():
        exe = pythonw
    return winapi.run_as_admin(str(exe), [str(Path(sys.argv[0]).resolve()), *args])


def _ipv6() -> bool:
    """IPv6 в системе работает (TUN получает и адрес IPv6)."""
    try:
        with socket.socket(socket.AF_INET6) as s:
            s.bind(("::1", 0))
        return True
    except OSError:
        return False


def _exe_name(name: str) -> str:
    return f"{name}.exe" if sys.platform == "win32" else name


def _find_exe(name: str, near: str = "") -> str:
    """name без .exe: рядом с near (путь к другому exe), рядом с run.pyw, в core\\, в PATH."""
    exe = _exe_name(name)
    here = Path(sys.argv[0]).resolve().parent
    dirs = ([Path(near).parent] if near else []) + [here, here / "core"]
    for d in dirs:
        if (d / exe).is_file():
            return str(d / exe)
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
        self.tun_state = State.STOPPED
        self.tun_detail = ""
        self.connections: list[dict] = []    # Clash API sing-box: GET /connections
        self.traffic = (0.0, 0.0)             # суммарно ↑ ↓, Б/с
        self._conn_prev: tuple[float, int, int] | None = None
        self._ops = ThreadPoolExecutor(1, thread_name_prefix="ops")      # всё, что меняет ядро — строго по очереди
        self._net = ThreadPoolExecutor(4, thread_name_prefix="net")      # подписки и пинг
        self._tun = ThreadPoolExecutor(1, thread_name_prefix="tun")      # запуск и перезапуск sing-box
        self._gen = itertools.count(1)
        # port → ((server_id, raw, listen), фрагмент): неизменённый порт отдаётся ядру тем же фрагментом
        self._applied: dict[int, tuple[tuple, xrayconf.Fragment]] = {}
        if not store.settings.xray_path:
            store.settings.xray_path = _find_exe("xray")
        if not store.settings.singbox_path:
            store.settings.singbox_path = _find_exe("sing-box", store.settings.xray_path)
        self.core = self._new_core()
        self.router = self._new_router()

    # --- вспомогательное ---

    def emit(self, *event) -> None:
        self.events.put(event)

    def _new_core(self) -> XrayCore:
        s = self.store.settings
        return XrayCore(s.xray_path, self._on_core, s.loglevel, s.probe_url)

    def _new_router(self) -> Router | RemoteRouter:
        """TUN требует прав администратора: без них sing-box запускается через посредника с UAC,
        само приложение не перезапускается."""
        args = self.store.settings.singbox_path, self.store.path.parent / "sing-box.json", self._on_router
        return Router(*args) if winapi.is_admin() else RemoteRouter(*args, spawn=_spawn_helper)

    def _on_router(self, kind: str, data: dict) -> None:
        if kind == "state":
            self.tun_state, self.tun_detail = data["state"], data["detail"]
            self.emit("tun")
        elif kind == "log":
            self.emit("log", data["line"])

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

    def _singbox_ok(self) -> tuple[bool, str]:
        path = self.store.settings.singbox_path
        if not path or not Path(path).is_file():
            return False, "Не найден sing-box.exe — укажите путь в настройках"
        try:
            return True, SingBox(path).version()
        except RuntimeError as e:
            return False, str(e)

    def update_settings(self, new: Settings) -> None:
        """Сохранить настройки; изменения конфига ядра перезапускают его, sing-box получает новый конфиг."""
        old, self.store.settings = self.store.settings, new
        self.store.save()
        self.emit("bindings")  # адрес прослушивания в карточках портов
        if old.singbox_path != new.singbox_path:
            self._submit(self._tun, self._replace_router)
        if any(getattr(old, f) != getattr(new, f) for f in CORE_SETTINGS):
            self.restart_core()
        else:
            self._resync_routing()

    def _replace_router(self) -> None:
        self.router.close()
        self.router = self._new_router()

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
        """Привести ядро к желаемому состоянию: включённые привязки → порты в xray, затем правила → sing-box."""
        self._submit(self._ops, self._sync)

    def _sync(self) -> None:
        try:
            self._sync_ports()
        finally:
            self._sync_routing()

    def _sync_ports(self) -> None:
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

    # --- маршрутизация по приложениям ---

    def port_up(self, binding_id: str) -> bool:
        """Порт передан ядру и не занят другой программой: на него можно слать трафик."""
        b = self.store.binding(binding_id)
        return bool(b and b.port in self._applied and b.port not in self.port_errors)

    def _rule_target(self, rule: Rule) -> int | str:
        """Куда правило отправляет трафик сейчас: локальный порт, DIRECT или BLOCK."""
        if rule.action != PORT:
            return rule.action
        b = self.store.binding(rule.port_id)
        return b.port if b and self.port_up(b.id) else rule.on_port_down

    def _resync_routing(self) -> None:
        self._submit(self._ops, self._sync_routing)

    def _sync_routing(self) -> None:
        """Правила → конфиг sing-box. Считается в потоке ядра (набор поднятых портов), применяется в своём."""
        s = self.store.settings
        config, problem = None, ""
        if s.routing_enabled:
            ok, msg = self._singbox_ok()
            problem = "" if ok else msg
        if s.routing_enabled and not problem:
            routes = [singconf.Route(self._rule_target(r), r.processes, r.domains, r.ip_cidr, r.ports)
                      for r in self.store.rules if r.enabled]
            protect = sorted({Path(p).name for p in (s.xray_path, s.singbox_path, _exe_name("xray"),
                                                      _exe_name("sing-box")) if p})
            config = singconf.config(routes, s.default_action, protect, s.clash_api_port, s.clash_api_secret,
                                     s.loglevel, _ipv6())
            if self.tun_state == State.STOPPED:
                self._warn_conflicts()
        self._submit(self._tun, self._apply_routing, config, problem)

    def _apply_routing(self, config: dict | None, problem: str) -> None:
        """problem — почему sing-box не запускается при включённой маршрутизации."""
        self.router.apply(config)
        if problem:
            self.tun_state, self.tun_detail = State.FAILED, problem
            self.emit("tun")

    def _warn_conflicts(self) -> None:
        own = Path(self.store.settings.singbox_path).resolve()
        found = set()
        for name, path in winapi.processes():
            if name.lower() in _CONFLICTS:
                found.add(_CONFLICTS[name.lower()])
            elif name.lower() in ("sing-box.exe", "sing-box") and (not path or Path(path).resolve() != own):
                found.add(path or name)  # проверка — пока свой sing-box не запущен; путь чужого с правами не прочитать
        if found:
            self.emit("error", "Запущены программы, которые тоже перехватывают трафик: " + ", ".join(sorted(found))
                      + ". Их TUN-режим или Proxifier конфликтует с маршрутизацией — выключите их.")

    def set_routing(self, on: bool) -> None:
        """Включение переключателем снова разрешает запрос UAC, если прежний был отклонён."""
        if on and isinstance(self.router, RemoteRouter):
            self.router.declined = False
        self.store.settings.routing_enabled = on
        self.store.save()
        self.emit("tun")
        self._resync_routing()

    def set_default_action(self, action: str) -> None:
        self.store.settings.default_action = action
        self.store.save()
        self._resync_routing()

    def check_rule(self, rule: Rule) -> str:
        """'' или текст ошибки."""
        try:
            singconf.port_items(rule.ports)
            singconf.check_cidr(rule.ip_cidr)
        except ValueError as e:
            return str(e)
        if rule.action == PORT and not self.store.binding(rule.port_id):
            return "выберите порт"
        return ""

    def save_rule(self, rule: Rule) -> None:
        """Новое правило — в конец списка, существующее (тот же id) заменяется на месте."""
        rules = self.store.rules
        i = next((i for i, r in enumerate(rules) if r.id == rule.id), None)
        if i is None:
            rules.append(rule)
        else:
            rules[i] = rule
        self._rules_changed()

    def duplicate_rule(self, rule_id: str) -> Rule | None:
        r = self.store.rule(rule_id)
        if not r:
            return None
        copy = replace(r, id=Rule().id, processes=list(r.processes), domains=list(r.domains),
                       ip_cidr=list(r.ip_cidr), ports=list(r.ports))
        self.store.rules.insert(self.store.rules.index(r) + 1, copy)
        self._rules_changed()
        return copy

    def remove_rule(self, rule_id: str) -> None:
        self.store.rules = [r for r in self.store.rules if r.id != rule_id]
        self._rules_changed()

    def move_rule(self, rule_id: str, delta: int) -> None:
        rules = self.store.rules
        r = self.store.rule(rule_id)
        if not r:
            return
        i = rules.index(r)
        j = max(0, min(len(rules) - 1, i + delta))
        if i != j:
            rules.insert(j, rules.pop(i))
            self._rules_changed()

    def set_rule_enabled(self, rule_id: str, on: bool) -> None:
        if r := self.store.rule(rule_id):
            r.enabled = on
            self._rules_changed()

    def _rules_changed(self) -> None:
        self.store.save()
        self.emit("rules")
        self._resync_routing()

    # --- соединения (Clash API) ---

    def poll_connections(self) -> None:
        """Обновить self.connections и self.traffic в фоне, затем событие "conns".
        Скорость — по приросту uploadTotal/downloadTotal: /traffic — поток, одним запросом его не прочитать."""
        api = self.router.api
        if not api:
            self.connections, self.traffic, self._conn_prev = [], (0.0, 0.0), None
            self.emit("conns")
            return

        def work():
            try:
                data = api.connections()
            except ClashError as e:
                self.connections, self._conn_prev = [], None
                self.emit("log", f"[xrayhub] Clash API: {e}")
            else:
                now, up, down = time.monotonic(), data.get("uploadTotal", 0), data.get("downloadTotal", 0)
                if prev := self._conn_prev:
                    dt = max(now - prev[0], 1e-6)
                    self.traffic = (max(up - prev[1], 0) / dt, max(down - prev[2], 0) / dt)
                self._conn_prev = (now, up, down)
                self.connections = data.get("connections") or []
            self.emit("conns")
        self._submit(self._net, work)

    def close_connections(self, ids: list[str] | None = None) -> None:
        """Разорвать соединения по id; None — все."""
        api = self.router.api
        if not api:
            return

        def work():
            try:
                for cid in ids if ids is not None else [""]:
                    api.close(cid)
            except ClashError as e:
                self.emit("error", f"Не удалось разорвать соединение: {e}")
            self.poll_connections()
        self._submit(self._net, work)

    def shutdown(self) -> None:
        """sing-box останавливается обязательно: иначе остаются TUN и изменённые маршруты."""
        self.store.save()
        self.router.close()
        self.core.stop()
        self._net.shutdown(wait=False, cancel_futures=True)
        self._ops.shutdown(wait=False, cancel_futures=True)
        self._tun.shutdown(wait=False, cancel_futures=True)
