"""Ядро: один процесс xray на все порты — наблюдение, перезапуск, горячая перенастройка через API."""
from __future__ import annotations

import socket
import threading
import time
from enum import Enum
from typing import Callable

from xrayhub.common import winapi
from xrayhub.common.runtime.xray import ApiError, Xray, free_port
from . import xrayconf
from .xrayconf import Fragment

_WATCH_INTERVAL = 2.0
_API_FAILS_BEFORE_RESTART = 3
_BACKOFF = (1, 2, 4, 8, 16, 30)
_STABLE_AFTER = 60  # секунд работы без сбоев — счётчик backoff сбрасывается


def _port_free(port: int, host: str = "127.0.0.1") -> bool:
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


class _PortBusy(ApiError):
    pass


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
_EventCb = Callable[[str, dict], None]


class XrayCore:
    """Один процесс xray на все локальные порты. Методы потокобезопасны; события приходят
    из фоновых потоков — GUI должен перекладывать их в свой поток."""

    def __init__(self, xray: str, on_event: _EventCb, loglevel: str = "warning",
                 probe_url: str = xrayconf.DEFAULT_PROBE_URL) -> None:
        self._on_event = on_event
        self._xray = Xray(xray, on_line=self._log)
        self._loglevel, self._probe_url = loglevel, probe_url
        self.fragments: dict[int, Fragment] = {}
        self.active: set[int] = set()  # порты, реально поднятые в текущем процессе
        self._state = State.STOPPED
        self._lock = threading.RLock()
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
            self._xray.stop()
            self._set_state(State.STOPPED)

    def _restart(self, reason: str = "") -> None:
        with self._lock:
            self._set_state(State.RESTARTING, reason)
            self._xray.stop()  # до проверки портов в _launch: иначе свои же порты окажутся заняты
            self._launch()

    def set_fragment(self, frag: Fragment) -> None:
        """Добавить порт или заменить сервер на порту. Остальные порты не затрагиваются."""
        with self._lock:
            old = self.fragments.get(frag.port) if frag.port in self.active else None
            self.fragments[frag.port] = frag
            if self._state != State.RUNNING:
                return
            try:
                self._hot_apply(old, frag)
                self.active.add(frag.port)
                self._emit("port", {"port": frag.port, "ok": True, "error": ""})
            except _PortBusy as e:
                self._emit("port", {"port": frag.port, "ok": False, "error": str(e)})
            except ApiError as e:
                self._log(f"[xrayhub] горячее применение не удалось, перезапуск: {e}")
                self._restart("перенастройка")

    def remove_fragment(self, port: int) -> None:
        with self._lock:
            old = self.fragments.pop(port, None)
            if not old or self._state != State.RUNNING or port not in self.active:
                return
            self.active.discard(port)
            api = self._xray.api
            try:
                api.remove_rules(old.rule_tags)
                api.remove_inbound(old.inbound["tag"])
                api.remove_outbounds(old.outbound_tags)
            except ApiError as e:
                self._log(f"[xrayhub] удаление порта {port}: {e}; перезапуск")
                self._restart("перенастройка")

    # --- внутреннее ---

    def _emit(self, kind: str, data: dict) -> None:
        try:
            self._on_event(kind, data)
        except Exception:  # noqa: BLE001 — ошибка в подписчике не должна ронять ядро
            pass

    def _log(self, line: str) -> None:
        self._emit("log", {"line": line})

    def _set_state(self, state: State, detail: str = "") -> None:
        self._state = state
        self._emit("state", {"state": state, "detail": detail})

    def _launch(self) -> None:
        self._set_state(State.STARTING)
        busy = [p for p in self.fragments if not _port_free(p, "127.0.0.1")]
        for p in busy:
            self._emit("port", {"port": p, "ok": False, "error": "порт занят другой программой"})
        frags = [f for p, f in self.fragments.items() if p not in busy]

        api_port = free_port()
        config = xrayconf.full_config(xrayconf.base_config(api_port, self._loglevel, self._probe_url), frags)
        self.active = set()
        self._prev = None
        self._api_fails = 0
        try:
            self._xray.start(config, api_port)
        except OSError as e:
            self._fail(f"не удалось запустить xray: {e}")
            return
        if not self._xray.wait_api(10):
            if self._xray.alive:
                self._xray.stop()
                self._fail("API xray не ответил за 10 с")
            else:
                self._fail("xray завершился при запуске:\n" + self._xray.last_lines(8))
            return

        self._started_at = time.monotonic()
        self.active = {f.port for f in frags}
        self._set_state(State.RUNNING)
        for f in frags:
            self._emit("port", {"port": f.port, "ok": True, "error": ""})

    def _fail(self, detail: str) -> None:
        self._set_state(State.FAILED, detail)
        if self._want_running:
            delay = _BACKOFF[min(self._attempt, len(_BACKOFF) - 1)]
            self._attempt += 1
            self._restart_at = time.monotonic() + delay
            self._log(f"[xrayhub] повторный запуск через {delay} с")

    def _hot_apply(self, old: Fragment | None, new: Fragment) -> None:
        api = self._xray.api
        if old is None or old.inbound != new.inbound:
            if old is not None:
                api.remove_inbound(old.inbound["tag"])
            elif not _port_free(new.port):
                raise _PortBusy("порт занят другой программой")
            api.add_inbound(new.inbound)
        api.add_outbounds(new.outbounds)
        if old is not None:
            # Пока новых правил нет, трафик порта падает в маршрут по умолчанию — block, не direct.
            api.remove_rules(old.rule_tags)
        api.add_routing(new.routing())
        if old is not None:
            api.remove_outbounds(old.outbound_tags)

    def _watchdog(self) -> None:
        while self._want_running:
            self._wake.wait(_WATCH_INTERVAL)
            self._wake.clear()
            with self._lock:
                if not self._want_running:
                    return
                if self._state == State.FAILED:
                    if time.monotonic() >= self._restart_at:
                        self._launch()
                    continue
                if self._state != State.RUNNING:
                    continue
                if not self._xray.alive:
                    self._fail(f"xray неожиданно завершился (код {self._xray.returncode}):\n"
                               + self._xray.last_lines(8))
                    continue
                if time.monotonic() - self._started_at > _STABLE_AFTER:
                    self._attempt = 0
                api = self._xray.api
            try:
                stats, sysinfo = api.stats(), api.sys_stats()
                self._api_fails = 0
            except ApiError as e:
                self._api_fails += 1
                if self._api_fails >= _API_FAILS_BEFORE_RESTART:
                    self._log(f"[xrayhub] API не отвечает ({e}), перезапуск")
                    self._restart("API не отвечает")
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
