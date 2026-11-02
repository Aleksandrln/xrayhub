"""Ядро: один процесс xray на все порты — наблюдение, перезапуск, горячая перенастройка через API."""
from __future__ import annotations

import math
import re
import threading
import time
from typing import Callable

from common import loopback
from engine.status import State
from . import config as xray_config
from .config import Fragment
from .program import ApiError, Xray, start_error

_WATCH_INTERVAL = 2.0
_API_FAILS_BEFORE_RESTART = 3
_BACKOFF = (1, 2, 4, 8, 16, 30)
_STABLE_AFTER = 60  # секунд работы без сбоев — счётчик backoff сбрасывается
_BANNER = re.compile(r"Xray \S+")  # первая строка вывода `xray run`: «Xray 26.3.27 (Xray, …) …»
_STAMP = re.compile(r"^\d{4}/\d\d/\d\d \d\d:\d\d:\d\d(\.\d+)? ")  # время xray: в файле лога своё


# on_event(kind, data):
#   "state"  {"state": State, "detail": str}
#   "log"    {"line": str}   — вывод xray с префиксом [xray], без его времени
#   "stats"  {"ports": {port: {"up": B/s, "down": B/s, "up_total": B, "down_total": B}}, "sys": dict}
#   "port"   {"port": int, "ok": bool, "error": str}   — результат применения фрагмента
_EventCb = Callable[[str, dict], None]


class _Rejected(ApiError):
    """xray отклонил шаг перенастройки, API отвечает: добавленное шагом удалено."""


def _rollback(call: Callable[[list], None], items: list) -> None:
    """Откат шага по одному: часть items xray мог и не принять, их ошибки пропускаются."""
    for i in items:
        try:
            call([i])
        except ApiError:
            pass


class XrayCore:
    """Один процесс xray на все локальные порты. Методы потокобезопасны; события приходят
    из фоновых потоков — GUI должен перекладывать их в свой поток."""

    def __init__(self, xray: str, on_event: _EventCb, loglevel: str = "warning",
                 probe_url: str = xray_config.DEFAULT_PROBE_URL) -> None:
        self._on_event = on_event
        self.version = ""   # «Xray 26.3.27» из вывода запущенного процесса
        self._xray = Xray(xray, on_line=self._on_output)
        self._loglevel, self._probe_url = loglevel, probe_url
        self.fragments: dict[int, Fragment] = {}  # что должно быть в процессе
        self._live: dict[int, Fragment] = {}      # что реально в нём поднято; от этого считается дифф
        self._rejected: dict[int, Fragment] = {}  # фрагменты, которые xray не принял: до нового или перезапуска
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

    @property
    def live(self) -> dict[int, Fragment]:
        """Фрагменты, реально поднятые в текущем процессе: порт → фрагмент."""
        return dict(self._live)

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
        поэтому для неизменённых портов передаются прежние объекты (с прежним gen). Фрагмент, который xray
        не принял, — событие port с ошибкой, порт остаётся как был (прежний сервер или не поднят)."""
        with self._lock:
            self.fragments = dict(frags)
            if self._state != State.RUNNING:
                return
            try:
                self._hot_apply()
            except ApiError as e:
                self._log(f"[xrayhub] API xray не отвечает, перезапуск: {e}")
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
        if not self.version and (m := _BANNER.match(line)):
            self.version = m.group()
        self._log("[xray] " + _STAMP.sub("", line, count=1))

    def _set_state(self, state: State, detail: str = "") -> None:
        self._state = state
        self._notify("state", {"state": state, "detail": detail})

    def _launch(self) -> None:
        """Процесс с базовым конфигом, порты — через API, как при перенастройке: фрагмент, который xray не принял,
        не мешает остальным портам. Отклонённые прежде фрагменты пробуются снова."""
        self._set_state(State.STARTING)
        api_port = loopback.free_port()
        self._live, self._rejected = {}, {}
        self._prev = None
        self._api_fails = 0
        try:
            self._xray.start(xray_config.base_config(api_port, self._loglevel, self._probe_url), api_port)
        except OSError as e:
            self._fail(start_error(e), retry=False)
            return
        if not self._xray.wait_api(10):
            if self._xray.alive:
                self._xray.stop()
                self._fail("API xray не ответил за 10 с")
            else:
                self._fail("xray завершился при запуске:\n" + self._xray.last_lines(8))
            return
        try:
            self._hot_apply()
        except ApiError as e:
            self._xray.stop()
            self._fail(f"API xray не ответил при добавлении портов: {e}")
            return
        self._started_at = time.monotonic()
        self._set_state(State.RUNNING)

    def _free_ports(self, frags: dict[int, Fragment]) -> dict[int, Fragment]:
        """frags без портов, занятых другой программой (о них — событие с ошибкой)."""
        out = {}
        for p, f in frags.items():
            if loopback.port_free(p):
                out[p] = f
            else:
                self._notify("port", {"port": p, "ok": False, "error": "порт занят другой программой"})
        return out

    def _fail(self, detail: str, retry: bool = True) -> None:
        """retry False — процесс не запускается (нет файла, нет прав): повтора нет, FAILED до stop/start."""
        self._set_state(State.FAILED, detail)
        self._restart_at = math.inf
        if self._want_running and retry:
            delay = _BACKOFF[min(self._attempt, len(_BACKOFF) - 1)]
            self._attempt += 1
            self._restart_at = time.monotonic() + delay
            self._log(f"[xrayhub] повторный запуск через {delay} с")

    def _hot_apply(self) -> None:
        """_live → fragments. Сначала одним шагом; xray его не принял — изменённые порты по одному, хаб последним
        (его правила — копии правил поднятых портов). ApiError — API не отвечает."""
        self._rejected = {p: f for p, f in self._rejected.items() if self.fragments.get(p) == f}
        target = {p: self._live[p] if p in self._rejected else f for p, f in self.fragments.items()
                  if p not in self._rejected or p in self._live}
        try:
            self._step(target)
            return
        except _Rejected as e:
            self._log(f"[xrayhub] xray не принял перенастройку, порты применяются по одному: {e}")
        for p in sorted(target.keys() | self._live.keys(), key=lambda p: ((target.get(p) or self._live[p]).hub, p)):
            step = {q: f for q, f in self._live.items() if q != p} | ({p: target[p]} if p in target else {})
            if step == self._live:
                continue
            try:
                self._step(step)
            except _Rejected as e:
                if p not in target:
                    raise
                self._rejected[p] = target[p]
                self._log(f"[xrayhub] порт {p}: xray не принял конфиг сервера: {e}")
                kept = "; работает прежний сервер" if p in self._live else ""
                self._notify("port", {"port": p, "ok": False,
                                      "error": f"xray не принял конфиг сервера{kept} (подробности — в логе)"})

    def _step(self, target: dict[int, Fragment]) -> None:
        """Дифф _live → target через API. Правила и балансировщики заменяются целиком одним вызовом:
        порт переключается на новые outbounds внутри xray, а не между вызовами API, старые балансировщики
        удаляются (по одному API их не удалить). Новые outbounds добавляются до замены, старые удаляются после.
        Замена правил изредка роняет запрос, который маршрутизируется в этот момент, поэтому — только при изменении.
        Вызов отклонён, а API отвечает — добавленное удаляется, снятые inbounds возвращаются, _Rejected:
        отклонённый adrules правила процесса не меняет."""
        api, old = self._xray.api, self._live
        kept = {p: f for p, f in target.items() if p in old and old[p].inbound == f.inbound}
        replaced = [p for p in target if p in old and p not in kept]
        # Свой порт после rmi на занятость не проверяется: xray может освободить его не сразу.
        added = {p: target[p] for p in replaced} | self._free_ports({p: f for p, f in target.items() if p not in old})
        live = kept | added
        old_obs = {t for f in old.values() for t in f.outbound_tags}
        new_obs = [o for f in live.values() for o in f.outbounds if o["tag"] not in old_obs]
        routing = xray_config.routing(list(live.values()))
        try:
            api.add_outbounds(new_obs)
            api.remove_inbounds([old[p].inbound["tag"] for p in replaced])
            api.add_inbounds([f.inbound for f in added.values()])
            if routing != xray_config.routing(list(old.values())):
                api.set_routing({"routing": routing})
        except ApiError as e:
            if not api.ready():
                raise
            _rollback(api.remove_inbounds, [f.inbound["tag"] for f in added.values()])
            _rollback(api.add_inbounds, [old[p].inbound for p in replaced])
            _rollback(api.remove_outbounds, [o["tag"] for o in new_obs])
            raise _Rejected(str(e)) from e
        api.remove_inbounds([f.inbound["tag"] for p, f in old.items() if p not in target])
        api.remove_outbounds(sorted(old_obs - {t for f in live.values() for t in f.outbound_tags}))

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
        ведёт (Fragment.app_rules): он входит в xray через хаб, счётчики inbound порта его не видят."""
        now = time.monotonic()
        prev_t, prev = self._prev or (now, stats)
        dt = max(now - prev_t, 1e-6)
        self._prev = (now, stats)
        live = dict(self._live)
        names = {p: [f"inbound>>>{xray_config.inbound_tag(p)}"] for p, f in live.items() if not f.app_rules}
        for f in live.values():
            for user, p in f.app_rules.items():
                if p in names:
                    names[p].append(f"user>>>{user}")

        def total(keys: list[str], direction: str) -> tuple[int, float]:
            keys = [f"{k}>>>traffic>>>{direction}" for k in keys]
            return (sum(stats.get(k, 0) for k in keys),
                    sum(max(stats.get(k, 0) - prev.get(k, stats.get(k, 0)), 0) for k in keys) / dt)

        out = {}
        for port, keys in names.items():
            (up_total, up), (down_total, down) = total(keys, "uplink"), total(keys, "downlink")
            out[port] = {"up": up, "down": down, "up_total": up_total, "down_total": down_total}
        return out
