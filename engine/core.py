"""Ядро: один процесс xray на все порты — наблюдение, перезапуск, горячая перенастройка через API."""
from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from enum import Enum
from typing import Callable

from common import loopback
from common.runtime.xray import ApiError, Xray
from . import xrayconf
from .xrayconf import Fragment

_WATCH_INTERVAL = 2.0
_API_FAILS_BEFORE_RESTART = 3
_BACKOFF = (1, 2, 4, 8, 16, 30)
_STABLE_AFTER = 60  # секунд работы без сбоев — счётчик backoff сбрасывается
# loopback передаёт соединение в диспетчер повторно с тем же пользователем: счётчик пользователя хаба — дважды
_HUB_USER_COUNTS = 2
_STAMP = re.compile(r"^\d{4}/\d\d/\d\d \d\d:\d\d:\d\d(\.\d+)? ")  # время xray: в файле лога своё


class State(str, Enum):
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    RESTARTING = "restarting"
    FAILED = "failed"


@dataclass(frozen=True)
class Status:
    """Состояние процесса (xray или sing-box) и причина сбоя — событие "state"."""
    state: State = State.STOPPED
    detail: str = ""


# on_event(kind, data):
#   "state"  {"state": State, "detail": str}
#   "log"    {"line": str}   — вывод xray с префиксом [xray], без его времени
#   "stats"  {"ports": {port: {"up": B/s, "down": B/s, "up_total": B, "down_total": B}}, "sys": dict}
#   "port"   {"port": int, "ok": bool, "error": str}   — результат применения фрагмента
_EventCb = Callable[[str, dict], None]


class XrayCore:
    """Один процесс xray на все локальные порты. Методы потокобезопасны; события приходят
    из фоновых потоков — GUI должен перекладывать их в свой поток."""

    def __init__(self, xray: str, on_event: _EventCb, loglevel: str = "warning",
                 probe_url: str = xrayconf.DEFAULT_PROBE_URL) -> None:
        self._on_event = on_event
        self._xray = Xray(xray, on_line=self._on_output)
        self._loglevel, self._probe_url = loglevel, probe_url
        self.fragments: dict[int, Fragment] = {}  # что должно быть в процессе
        self._live: dict[int, Fragment] = {}      # что реально в нём поднято; от этого считается дифф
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

    @property
    def active(self) -> set[int]:
        """Порты, реально поднятые в текущем процессе."""
        return set(self._live)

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
            self._live = {}
            self._set_state(State.STOPPED)

    def _restart(self, reason: str = "") -> None:
        with self._lock:
            self._set_state(State.RESTARTING, reason)
            self._xray.stop()  # до проверки портов в _launch: иначе свои же порты окажутся заняты
            self._launch()

    def apply(self, frags: dict[int, Fragment]) -> None:
        """Привести порты процесса к frags (port → фрагмент). Порт с тем же фрагментом не затрагивается,
        поэтому для неизменённых портов передаются прежние объекты (с прежним gen)."""
        with self._lock:
            self.fragments = dict(frags)
            if self._state != State.RUNNING:
                return
            try:
                self._hot_apply()
            except ApiError as e:
                self._log(f"[xrayhub] горячее применение не удалось, перезапуск: {e}")
                self._restart("перенастройка")

    # --- внутреннее ---

    def _notify(self, kind: str, data: dict) -> None:
        try:
            self._on_event(kind, data)
        except Exception:  # noqa: BLE001 — ошибка в подписчике не должна ронять ядро
            pass

    def _log(self, line: str) -> None:
        self._notify("log", {"line": line})

    def _on_output(self, line: str) -> None:
        self._log("[xray] " + _STAMP.sub("", line, count=1))

    def _set_state(self, state: State, detail: str = "") -> None:
        self._state = state
        self._notify("state", {"state": state, "detail": detail})

    def _launch(self) -> None:
        self._set_state(State.STARTING)
        frags = self._free_ports(self.fragments)

        api_port = loopback.free_port()
        config = xrayconf.full_config(xrayconf.base_config(api_port, self._loglevel, self._probe_url),
                                      list(frags.values()))
        self._live = {}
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
        self._live = frags
        self._set_state(State.RUNNING)
        for p in frags:
            self._notify("port", {"port": p, "ok": True, "error": ""})

    def _free_ports(self, frags: dict[int, Fragment]) -> dict[int, Fragment]:
        """frags без портов, занятых другой программой (о них — событие с ошибкой)."""
        out = {}
        for p, f in frags.items():
            if loopback.port_free(p):
                out[p] = f
            else:
                self._notify("port", {"port": p, "ok": False, "error": "порт занят другой программой"})
        return out

    def _fail(self, detail: str) -> None:
        self._set_state(State.FAILED, detail)
        if self._want_running:
            delay = _BACKOFF[min(self._attempt, len(_BACKOFF) - 1)]
            self._attempt += 1
            self._restart_at = time.monotonic() + delay
            self._log(f"[xrayhub] повторный запуск через {delay} с")

    def _hot_apply(self) -> None:
        """Дифф _live → fragments через API. Правила и балансировщики заменяются целиком одним вызовом:
        порт переключается на новые outbounds внутри xray, а не между вызовами API, старые балансировщики
        удаляются (по одному API их не удалить). Новые outbounds добавляются до замены, старые удаляются после.
        Замена правил изредка роняет запрос, который маршрутизируется в этот момент, поэтому — только при изменении."""
        api, old = self._xray.api, self._live
        kept = {p: f for p, f in self.fragments.items() if p in old and old[p].inbound == f.inbound}
        changed = {p: f for p, f in self.fragments.items() if p not in kept}
        # Свой порт после rmi на занятость не проверяется: xray может освободить его не сразу.
        added = ({p: f for p, f in changed.items() if p in old}
                 | self._free_ports({p: f for p, f in changed.items() if p not in old}))
        api.remove_inbounds([f.inbound["tag"] for p, f in old.items() if p not in kept])
        api.add_inbounds([f.inbound for f in added.values()])
        live = kept | added

        old_obs = {t for f in old.values() for t in f.outbound_tags}
        new_obs = {t for f in live.values() for t in f.outbound_tags}
        api.add_outbounds([o for f in live.values() for o in f.outbounds if o["tag"] not in old_obs])
        routing = xrayconf.routing(list(live.values()))
        if routing != xrayconf.routing(list(old.values())):
            api.set_routing({"routing": routing})
        api.remove_outbounds(sorted(old_obs - new_obs))

        self._live = live
        for p, f in live.items():
            if old.get(p) != f:
                self._notify("port", {"port": p, "ok": True, "error": ""})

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
            self._notify("stats", {"ports": self._rates(stats), "sys": sysinfo})

    def _rates(self, stats: dict[str, int]) -> dict[int, dict]:
        """Скорость и объём портов. Трафик пользователя хаба (маршрутизация по приложениям) — в порт, куда он
        ведёт (Fragment.users): через loopback счётчики inbound порта его не видят."""
        now = time.monotonic()
        prev_t, prev = self._prev or (now, stats)
        dt = max(now - prev_t, 1e-6)
        self._prev = (now, stats)
        live = dict(self._live)
        names = {p: [(f"inbound>>>{xrayconf.inbound_tag(p)}", 1)] for p, f in live.items() if not f.users}
        for f in live.values():
            for user, p in f.users.items():
                if p in names:
                    names[p].append((f"user>>>{user}", _HUB_USER_COUNTS))

        def total(keys: list[tuple[str, int]], direction: str) -> tuple[int, float]:
            keys = [(f"{k}>>>traffic>>>{direction}", n) for k, n in keys]
            return (sum(stats.get(k, 0) // n for k, n in keys),
                    sum(max(stats.get(k, 0) - prev.get(k, stats.get(k, 0)), 0) / n for k, n in keys) / dt)

        out = {}
        for port, keys in names.items():
            (up_total, up), (down_total, down) = total(keys, "uplink"), total(keys, "downlink")
            out[port] = {"up": up, "down": down, "up_total": up_total, "down_total": down_total}
        return out
