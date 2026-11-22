"""Ядро: основной процесс xray — серверы всех групп и хаб; наблюдение, перезапуск, горячая перенастройка через API."""
from __future__ import annotations

import math
import re
import threading
import time
from typing import Callable

from common import loopback
from common.texts import T
from engine.status import CoreEvent, PortStats, State
from . import config as xray_config
from .config import Fragment
from .program import ApiError, Xray, log_line, start_error

_WATCH_INTERVAL = 2.0
_API_FAILS_BEFORE_RESTART = 3
BACKOFF = (1, 2, 4, 8, 16, 30)  # паузы перед повторным запуском, с
_STABLE_AFTER = 60  # секунд работы без сбоев — счётчик backoff сбрасывается
_BANNER = re.compile(r"Xray \S+")  # первая строка вывода `xray run`: «Xray 26.3.27 (Xray, …) …»


EventCb = Callable[[CoreEvent, dict], None]  # подписчик событий процесса (служба)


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
    """Основной процесс xray: серверы групп (фрагменты по портам) и вход хаба, куда приходят передние процессы
    портов и sing-box. Методы потокобезопасны; события приходят из фоновых потоков — GUI должен перекладывать их
    в свой поток."""

    def __init__(self, xray: str, on_event: EventCb, secret: str, loglevel: str = "warning",
                 probe_url: str = xray_config.DEFAULT_PROBE_URL) -> None:
        """secret — для UUID пользователей хаба (loopback.user_id)."""
        self._on_event = on_event
        self.version = ""   # «Xray 26.3.27» из вывода запущенного процесса
        self._xray = Xray(xray, on_line=self._on_output)
        self._loglevel, self._probe_url, self._secret = loglevel, probe_url, secret
        self.hub_port = loopback.free_port()  # занят при запуске — новый, событие HUB
        self.fragments: dict[int, Fragment] = {}  # что должно быть в процессе
        self.users: dict[str, int] = {}           # пользователь хаба → порт группы: что должно быть
        self._live: dict[int, Fragment] = {}      # что реально в нём поднято; от этого считается дифф
        self._live_users: dict[str, int] = {}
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
            self._live, self._live_users = {}, {}
            self._set_state(State.STOPPED)

    def _restart(self, reason: str = "") -> None:
        with self._lock:
            self._set_state(State.RESTARTING, reason)
            self._xray.stop()  # до проверки портов в _launch: иначе свои же порты окажутся заняты
            self._launch()

    def apply(self, frags: dict[int, Fragment], users: dict[str, int]) -> None:
        """Привести процесс к frags (порт → фрагмент) и users (пользователь хаба → порт). Порт с тем же фрагментом
        не затрагивается, поэтому для неизменённых портов передаются прежние объекты (с прежним gen). Фрагмент,
        который xray не принял, — событие port с ошибкой, порт остаётся как был (прежний сервер или не поднят)."""
        with self._lock:
            self.fragments, self.users = dict(frags), dict(users)
            if self._state != State.RUNNING:
                return
            try:
                self._hot_apply()
            except ApiError as e:
                self._log(T.xray.api_restart.format(error=e))
                self._restart(T.xray.reason_reconfig)

    # --- внутреннее ---

    def _notify(self, kind: CoreEvent, data: dict) -> None:
        try:
            self._on_event(kind, data)
        except Exception:  # noqa: BLE001 — ошибка в подписчике не должна ронять ядро
            pass

    def _log(self, line: str) -> None:
        self._notify(CoreEvent.LOG, {"line": line})

    def _on_output(self, line: str) -> None:
        if not self.version and (m := _BANNER.match(line)):
            self.version = m.group()
        self._log(log_line("[xray] ", line))

    def _set_state(self, state: State, detail: str = "") -> None:
        self._state = state
        self._notify(CoreEvent.STATE, {"state": state, "detail": detail})

    def _launch(self) -> None:
        """Процесс с базовым конфигом, порты — через API, как при перенастройке: фрагмент, который xray не принял,
        не мешает остальным портам. Отклонённые прежде фрагменты пробуются снова."""
        self._set_state(State.STARTING)
        api_port = loopback.free_port()
        self._live, self._live_users, self._rejected = {}, {}, {}
        self._prev = None
        self._api_fails = 0
        if not loopback.port_free(self.hub_port):
            self.hub_port = loopback.free_port()
            self._notify(CoreEvent.HUB, {"port": self.hub_port})
        config = xray_config.base_config(api_port, self._loglevel, self._probe_url)
        config["inbounds"].append(xray_config.hub_inbound(self.hub_port, [], self._secret))
        try:
            self._xray.start(config, api_port)
        except OSError as e:
            self._fail(start_error(e), retry=False)
            return
        if not self._xray.wait_api(10):
            if self._xray.alive:
                self._xray.stop()
                self._fail(T.xray.api_timeout)
            else:
                self._fail(T.xray.exited_at_start.format(lines=self._xray.last_lines(8)))
            return
        try:
            self._hot_apply()
        except ApiError as e:
            self._xray.stop()
            self._fail(T.xray.api_ports.format(error=e))
            return
        self._started_at = time.monotonic()
        self._set_state(State.RUNNING)

    def _fail(self, detail: str, retry: bool = True) -> None:
        """retry False — процесс не запускается (нет файла, нет прав): повтора нет, FAILED до stop/start."""
        self._set_state(State.FAILED, detail)
        self._restart_at = math.inf
        if self._want_running and retry:
            delay = BACKOFF[min(self._attempt, len(BACKOFF) - 1)]
            self._attempt += 1
            self._restart_at = time.monotonic() + delay
            self._log(T.xray.retry.format(delay=delay))

    def _hot_apply(self) -> None:
        """_live → fragments. Сначала одним шагом; xray его не принял — изменённые порты по одному.
        ApiError — API не отвечает."""
        self._rejected = {p: f for p, f in self._rejected.items() if self.fragments.get(p) == f}
        target = {p: self._live[p] if p in self._rejected else f for p, f in self.fragments.items()
                  if p not in self._rejected or p in self._live}
        try:
            self._step(target)
            return
        except _Rejected as e:
            self._log(T.xray.reconfig_rejected.format(error=e))
        for p in sorted(target.keys() | self._live.keys()):
            step = {q: f for q, f in self._live.items() if q != p} | ({p: target[p]} if p in target else {})
            if step == self._live and self.users == self._live_users:
                continue
            try:
                self._step(step)
            except _Rejected as e:
                if p not in target:
                    raise
                self._rejected[p] = target[p]
                self._log(T.xray.port_rejected_log.format(port=p, error=e))
                kept = T.xray.kept if p in self._live else ""
                self._notify(CoreEvent.PORT, {"port": p, "ok": False,
                                              "error": T.xray.port_rejected.format(kept=kept)})

    def _step(self, target: dict[int, Fragment]) -> None:
        """Дифф _live → target и пользователей хаба → users через API. Правила и балансировщики заменяются целиком
        одним вызовом: порт переключается на новые outbounds внутри xray, а не между вызовами API, старые
        балансировщики удаляются (по одному API их не удалить). Новые outbounds и пользователи добавляются
        до замены, старые удаляются после. Замена правил изредка роняет запрос, который маршрутизируется в этот
        момент, поэтому — только при изменении. Вызов отклонён, а API отвечает — добавленное удаляется, _Rejected:
        отклонённый adrules правила процесса не меняет."""
        api, old, old_users, users = self._xray.api, self._live, self._live_users, self.users
        old_obs = {t for f in old.values() for t in f.outbound_tags}
        new_obs = [o for f in target.values() for o in f.outbounds if o["tag"] not in old_obs]
        new_users = [u for u in users if u not in old_users]
        routing = xray_config.routing(list(target.values()), users)
        try:
            api.add_outbounds(new_obs)
            if new_users:
                api.add_users(xray_config.hub_inbound(self.hub_port, new_users, self._secret))
            if routing != xray_config.routing(list(old.values()), old_users):
                api.set_routing({"routing": routing})
        except ApiError as e:
            if not api.ready():
                raise
            _rollback(lambda us: api.remove_users(xray_config.HUB_TAG, us), new_users)
            _rollback(api.remove_outbounds, [o["tag"] for o in new_obs])
            raise _Rejected(str(e)) from e
        api.remove_users(xray_config.HUB_TAG, [u for u in old_users if u not in users])
        api.remove_outbounds(sorted(old_obs - {t for f in target.values() for t in f.outbound_tags}))

        self._live, self._live_users = dict(target), dict(users)
        for p, f in target.items():
            if old.get(p) != f:
                self._notify(CoreEvent.PORT, {"port": p, "ok": True, "error": ""})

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
                    self._fail(T.xray.exited.format(code=self._xray.returncode, lines=self._xray.last_lines(8)))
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
                    self._log(T.xray.api_down.format(error=e))
                    self._restart(T.xray.reason_api)
                continue
            self._notify(CoreEvent.STATS, {"ports": self._rates(stats), "sys": sysinfo})

    def _rates(self, stats: dict[str, int]) -> dict[int, PortStats]:
        """Скорость портов и объём с прошлого вызова — по счётчикам пользователей хаба, ведущих в порт: по приращению
        каждого счётчика, новый счётчик — с нуля (пользователь, перешедший в порт, не приносит свой прежний объём),
        уменьшившийся — 0."""
        now = time.monotonic()
        prev_t, prev = self._prev or (now, stats)
        dt = max(now - prev_t, 1e-6)
        self._prev = (now, stats)
        names: dict[int, list[str]] = {p: [] for p in self._live}
        for user, p in dict(self._live_users).items():
            if p in names:
                names[p].append(f"user>>>{user}")

        def grown(keys: list[str], direction: str) -> int:
            keys = [f"{k}>>>traffic>>>{direction}" for k in keys]
            return sum(max(stats.get(k, 0) - prev.get(k, stats.get(k, 0)), 0) for k in keys)

        out = {}
        for port, keys in names.items():
            up, down = grown(keys, "uplink"), grown(keys, "downlink")
            out[port] = PortStats(up / dt, down / dt, up, down)
        return out
