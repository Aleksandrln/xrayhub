"""Управление процессом xray: запуск, наблюдение, горячая перенастройка через API, завершение."""
from __future__ import annotations

import collections
import json
import os
import socket
import subprocess
import threading
import time
from enum import Enum
from pathlib import Path
from typing import Callable

from . import winapi, xrayconf
from .xrayconf import Fragment

WATCH_INTERVAL = 2.0
API_FAILS_BEFORE_RESTART = 3
BACKOFF = (1, 2, 4, 8, 16, 30)
STABLE_AFTER = 60  # секунд работы без сбоев — счётчик backoff сбрасывается


def spawn_xray(xray: str, args: list[str]) -> subprocess.Popen:
    exe = Path(xray)
    env = dict(os.environ, XRAY_LOCATION_ASSET=str(exe.parent))  # geoip.dat / geosite.dat рядом с xray
    proc = subprocess.Popen(
        [str(exe), *args],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        cwd=str(exe.parent), env=env, creationflags=winapi.CREATE_NO_WINDOW,
    )
    winapi.bind_to_lifetime(proc)
    return proc


def run_with_config(xray: str, config: dict, test: bool = False) -> subprocess.Popen:
    args = ["run", "-format", "json", "-c", "stdin:"]
    proc = spawn_xray(xray, args[:1] + (["-test"] if test else []) + args[1:])
    proc.stdin.write(json.dumps(config).encode())
    proc.stdin.close()
    return proc


def xray_version(xray: str) -> str:
    try:
        r = subprocess.run([xray, "version"], capture_output=True, text=True, timeout=10,
                           creationflags=winapi.CREATE_NO_WINDOW)
        return (r.stdout.splitlines() or [r.stderr.strip()])[0]
    except (OSError, subprocess.SubprocessError) as e:
        raise RuntimeError(f"xray не запускается: {e}") from e


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def port_free(port: int, host: str = "127.0.0.1") -> bool:
    """Занят ли порт слушающим сокетом. На POSIX SO_REUSEADDR — как у Go/xray, иначе порт
    в TIME_WAIT после недавних соединений ложно считается занятым. На Windows SO_REUSEADDR
    разрешает перехват чужого порта, поэтому там обычный bind."""
    with socket.socket() as s:
        if not winapi.IS_WINDOWS:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, port))
            return True
        except OSError:
            return False


class ApiError(RuntimeError):
    pass


class PortBusy(ApiError):
    pass


class XrayApi:
    """Клиент gRPC API xray через `xray api …` (JSON → protobuf делает сам xray)."""

    def __init__(self, xray: str, port: int) -> None:
        self.xray, self.port = xray, port

    def _call(self, cmd: str, *args: str, payload: dict | None = None, timeout: float = 5) -> str:
        argv = [self.xray, "api", cmd, "-s", f"127.0.0.1:{self.port}", *args]
        if payload is not None:
            argv.append("stdin:")
        try:
            r = subprocess.run(argv, input=json.dumps(payload).encode() if payload is not None else None,
                               capture_output=True, timeout=timeout, creationflags=winapi.CREATE_NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise ApiError(f"{cmd}: {e}") from e
        out = r.stdout.decode(errors="replace")
        if r.returncode != 0:
            raise ApiError(f"{cmd}: {(out + r.stderr.decode(errors='replace')).strip()}")
        return out

    def add_inbound(self, ib: dict) -> None:
        self._call("adi", payload={"inbounds": [ib]})

    def remove_inbound(self, tag: str) -> None:
        self._call("rmi", tag)

    def add_outbounds(self, obs: list[dict]) -> None:
        if obs:
            self._call("ado", payload={"outbounds": obs})

    def remove_outbounds(self, tags: list[str]) -> None:
        if tags:
            self._call("rmo", *tags)

    def add_routing(self, routing: dict) -> None:
        self._call("adrules", "-append", payload=routing)

    def remove_rules(self, tags: list[str]) -> None:
        if tags:
            self._call("rmrules", *tags)

    def stats(self) -> dict[str, int]:
        data = json.loads(self._call("statsquery") or "{}")
        return {s["name"]: int(s.get("value", 0)) for s in data.get("stat", [])}

    def sys_stats(self) -> dict:
        return json.loads(self._call("statssys"))

    def balancer_info(self, tag: str) -> str:
        return self._call("bi", tag)


class State(str, Enum):
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    RESTARTING = "restarting"
    FAILED = "failed"


# on_event(kind, data):
#   "state"  {"state": State, "detail": str}
#   "log"    {"line": str}
#   "stats"  {"ports": {port: {"up": B/s, "down": B/s, "up_total": B, "down_total": B}}, "sys": dict}
#   "port"   {"port": int, "ok": bool, "error": str}   — результат применения фрагмента
EventCb = Callable[[str, dict], None]


class XrayCore:
    """Один процесс xray на все локальные порты. Методы потокобезопасны; события приходят
    из фоновых потоков — GUI должен перекладывать их в свой поток."""

    def __init__(self, xray: str, on_event: EventCb, loglevel: str = "warning",
                 probe_url: str = xrayconf.DEFAULT_PROBE_URL) -> None:
        self.xray, self.on_event = xray, on_event
        self.loglevel, self.probe_url = loglevel, probe_url
        self.fragments: dict[int, Fragment] = {}
        self.active: set[int] = set()  # порты, реально поднятые в текущем процессе
        self.state = State.STOPPED
        self.log_tail: collections.deque[str] = collections.deque(maxlen=300)
        self._lock = threading.RLock()
        self._proc: subprocess.Popen | None = None
        self._api: XrayApi | None = None
        self._want_running = False
        self._watch: threading.Thread | None = None
        self._wake = threading.Event()
        self._restart_at = 0.0
        self._attempt = 0
        self._started_at = 0.0
        self._api_fails = 0
        self._prev: tuple[float, dict[str, int]] | None = None

    # --- публичное API ---

    def start(self) -> None:
        with self._lock:
            self._want_running = True
            self._attempt = 0
            self._launch()
            if not self._watch or not self._watch.is_alive():
                self._watch = threading.Thread(target=self._watchdog, name="xray-watchdog", daemon=True)
                self._watch.start()

    def stop(self) -> None:
        with self._lock:
            self._want_running = False
            self._wake.set()
            self._kill()
            self._set_state(State.STOPPED)

    def restart(self, reason: str = "") -> None:
        with self._lock:
            self._set_state(State.RESTARTING, reason)
            self._kill()
            self._launch()

    def set_fragment(self, frag: Fragment) -> None:
        """Добавить порт или заменить сервер на порту. Остальные порты не затрагиваются."""
        with self._lock:
            old = self.fragments.get(frag.port) if frag.port in self.active else None
            self.fragments[frag.port] = frag
            if self.state != State.RUNNING:
                return
            try:
                self._hot_apply(old, frag)
                self.active.add(frag.port)
                self._emit("port", {"port": frag.port, "ok": True, "error": ""})
            except PortBusy as e:
                self._emit("port", {"port": frag.port, "ok": False, "error": str(e)})
            except ApiError as e:
                self._emit("log", {"line": f"[xrayhub] горячее применение не удалось, перезапуск: {e}"})
                self.restart("перенастройка")

    def remove_fragment(self, port: int) -> None:
        with self._lock:
            old = self.fragments.pop(port, None)
            if not old or self.state != State.RUNNING or port not in self.active:
                return
            self.active.discard(port)
            try:
                self._api.remove_rules(old.rule_tags)
                self._api.remove_inbound(old.inbound["tag"])
                self._api.remove_outbounds(old.outbound_tags)
            except ApiError as e:
                self._emit("log", {"line": f"[xrayhub] удаление порта {port}: {e}; перезапуск"})
                self.restart("перенастройка")

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    # --- внутреннее ---

    def _emit(self, kind: str, data: dict) -> None:
        try:
            self.on_event(kind, data)
        except Exception:  # noqa: BLE001 — ошибка в подписчике не должна ронять ядро
            pass

    def _set_state(self, state: State, detail: str = "") -> None:
        self.state = state
        self._emit("state", {"state": state, "detail": detail})

    def _launch(self) -> None:
        self._set_state(State.STARTING)
        busy = [p for p in self.fragments if not port_free(p, "127.0.0.1")]
        for p in busy:
            self._emit("port", {"port": p, "ok": False, "error": "порт занят другой программой"})
        frags = [f for p, f in self.fragments.items() if p not in busy]

        api_port = free_port()
        config = xrayconf.full_config(xrayconf.base_config(api_port, self.loglevel, self.probe_url), frags)
        self._api = XrayApi(self.xray, api_port)
        self.active = set()
        self._prev = None
        self._api_fails = 0
        try:
            self._proc = run_with_config(self.xray, config)
        except OSError as e:
            self._fail(f"не удалось запустить xray: {e}")
            return
        threading.Thread(target=self._pump, args=(self._proc,), name="xray-log", daemon=True).start()

        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if self._proc.poll() is not None:
                time.sleep(0.2)  # дать _pump дочитать вывод
                self._fail("xray завершился при запуске:\n" + "\n".join(list(self.log_tail)[-8:]))
                return
            try:
                self._api.sys_stats()
                break
            except ApiError:
                time.sleep(0.2)
        else:
            self._kill()
            self._fail("API xray не ответил за 10 с")
            return

        self._started_at = time.monotonic()
        self.active = {f.port for f in frags}
        self._set_state(State.RUNNING)
        for f in frags:
            self._emit("port", {"port": f.port, "ok": True, "error": ""})

    def _fail(self, detail: str) -> None:
        self._set_state(State.FAILED, detail)
        if self._want_running:
            delay = BACKOFF[min(self._attempt, len(BACKOFF) - 1)]
            self._attempt += 1
            self._restart_at = time.monotonic() + delay
            self._emit("log", {"line": f"[xrayhub] повторный запуск через {delay} с"})

    def _hot_apply(self, old: Fragment | None, new: Fragment) -> None:
        api = self._api
        if old is None or old.inbound != new.inbound:
            if old is not None:
                api.remove_inbound(old.inbound["tag"])
            elif not port_free(new.port):
                raise PortBusy("порт занят другой программой")
            api.add_inbound(new.inbound)
        api.add_outbounds(new.outbounds)
        if old is not None:
            # Пока новых правил нет, трафик порта падает в маршрут по умолчанию — block, не direct.
            api.remove_rules(old.rule_tags)
        api.add_routing(new.routing())
        if old is not None:
            api.remove_outbounds(old.outbound_tags)

    def _pump(self, proc: subprocess.Popen) -> None:
        for raw in proc.stdout:
            line = raw.decode(errors="replace").rstrip()
            if line:
                self.log_tail.append(line)
                self._emit("log", {"line": line})

    def _kill(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None or proc.poll() is not None:
            return
        proc.terminate()  # Windows: TerminateProcess; остальные ОС: SIGTERM
        try:
            proc.wait(3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()

    def _watchdog(self) -> None:
        while self._want_running:
            self._wake.wait(WATCH_INTERVAL)
            self._wake.clear()
            with self._lock:
                if not self._want_running:
                    return
                if self.state == State.FAILED:
                    if time.monotonic() >= self._restart_at:
                        self._launch()
                    continue
                if self.state != State.RUNNING:
                    continue
                if not self.running:
                    code = self._proc.returncode if self._proc else None
                    self._fail(f"xray неожиданно завершился (код {code}):\n" + "\n".join(list(self.log_tail)[-8:]))
                    continue
                if time.monotonic() - self._started_at > STABLE_AFTER:
                    self._attempt = 0
                api = self._api
            try:
                stats, sysinfo = api.stats(), api.sys_stats()
                self._api_fails = 0
            except (ApiError, json.JSONDecodeError) as e:
                self._api_fails += 1
                if self._api_fails >= API_FAILS_BEFORE_RESTART:
                    self._emit("log", {"line": f"[xrayhub] API не отвечает ({e}), перезапуск"})
                    self.restart("API не отвечает")
                continue
            self._emit("stats", {"ports": self._rates(stats), "sys": sysinfo})

    def _rates(self, stats: dict[str, int]) -> dict[int, dict]:
        now = time.monotonic()
        prev_t, prev = self._prev or (now, stats)
        dt = max(now - prev_t, 1e-6)
        self._prev = (now, stats)
        out = {}
        for port in list(self.active):
            tag = xrayconf.inbound_tag(port)
            up_k, down_k = f"inbound>>>{tag}>>>traffic>>>uplink", f"inbound>>>{tag}>>>traffic>>>downlink"
            up, down = stats.get(up_k, 0), stats.get(down_k, 0)
            out[port] = {
                "up": max(up - prev.get(up_k, up), 0) / dt,
                "down": max(down - prev.get(down_k, down), 0) / dt,
                "up_total": up, "down_total": down,
            }
        return out
