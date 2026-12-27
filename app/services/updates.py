"""Обновление программы: последний релиз GitHub, MSI языка установки со сверкой SHA-256, установка поверх (msiexec).
Пути запросов — common.fetch.any_way."""
from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
import textwrap
import threading
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from common import paths, winapi
from common.events import Event
from common.fetch import GroupPort, HttpStatus, any_way, download, fetch
from common.runtime import updater
from common.texts import T
from common.threads import ThreadPool
from app.state.store import Store

if TYPE_CHECKING:
    from email.message import Message

    from app.controller import PostEvent
    from common.runtime.guard import Guard

REPO = "AleksandrLn/XrayHub"   # GitHub: релизы и исходный код («О программе»)
_API = f"https://api.github.com/repos/{REPO}/releases"
_LATEST = f"{_API}/latest"   # без черновиков и pre-release; _API — последние 30 релизов вместе с pre-release
_PERIOD = 24 * 3600                           # с: автоматическая проверка — не чаще
_DOWNLOADS = Path(tempfile.gettempdir()) / "XrayHub-update"
_VERSION_FILE = paths.CONFIG / "version.txt"
_NEWS_WIDTH = 100                             # символов в пункте «Что нового»
_CHECK_ERRORS = (OSError, ValueError, KeyError, TypeError)   # нет связи, код ответа, непонятный ответ

IDLE, CHECKING, LATEST, AVAILABLE, DOWNLOADING, PREPARING, READY, UNGUARDED, FAILED = \
    "", "checking", "latest", "available", "downloading", "preparing", "ready", "unguarded", "failed"


def _current_version() -> str:
    try:
        return _VERSION_FILE.read_text("utf-8").strip()
    except OSError:
        return ""


def _number(version: str) -> tuple[int, ...]:
    """«v0.1.2» → (0, 1, 2); не номер — ()."""
    try:
        return tuple(int(p) for p in version.strip().lstrip("vV").split("."))
    except ValueError:
        return ()


@dataclass(frozen=True)
class _Release:
    version: str
    page: str          # страница релиза
    msi: str = ""      # URL MSI языка установки; пусто — копия не из MSI или файла нет: только страница
    sha256: str = ""   # из digest файла в API GitHub
    news: tuple[str, ...] = ()   # «Что нового» кратко (_news)


def _news(notes: str) -> tuple[str, ...]:
    """Описание релиза (Markdown) → по первому предложению от каждого пункта первого списка; списка нет — от первого
    абзаца. Вложенные пункты и следующие разделы не берутся."""
    items: list[str] = []
    plain = ""
    for line in notes.splitlines():
        if item := re.match(r"[-*+]\s+(.+)", line):
            items.append(item[1])
        elif line.startswith("#"):
            if items:
                break
        elif not plain:
            plain = line.strip()
    out = []
    for text in items or [plain]:
        text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text).replace("**", "").replace("`", "")
        text = re.split(r"(?<=[.!?])\s", text.strip(), maxsplit=1)[0].rstrip(".")
        out.append(textwrap.shorten(text, _NEWS_WIDTH, placeholder=" …"))
    return tuple(t for t in out if t)


def _parse_release(body: str, _headers: Message, culture: str) -> _Release:
    """Ответ _LATEST или _API (список: наибольшая версия) → _Release. culture — язык установки MSI (ru-RU,
    en-US); пусто — копия не из MSI. MSI — XrayHub-<версия>-<culture>.msi, нет такого — en-US."""
    d = json.loads(body)
    if isinstance(d, list):
        d = max(d, key=lambda r: _number(str(r["tag_name"])), default={})
    version = str(d.get("tag_name", "")).lstrip("vV")
    release = _Release(version, str(d.get("html_url", "")), news=_news(str(d.get("body") or "")))
    if not culture:
        return release
    assets = {a.get("name"): a for a in d.get("assets", [])}
    asset = assets.get(f"XrayHub-{version}-{culture}.msi") or assets.get(f"XrayHub-{version}-en-US.msi")
    digest = str(asset.get("digest") or "") if asset else ""
    if not digest.startswith("sha256:"):
        return release
    return replace(release, msi=str(asset["browser_download_url"]), sha256=digest.removeprefix("sha256:"))


class _Cancelled(Exception):
    """Загрузку отменил пользователь; не OSError — any_way не пробует следующий путь."""


class Updates:
    """Состояние — state (IDLE … FAILED), release, progress (0–1), error; изменение — событие update(auto).
    group_port — для common.fetch.any_way. block() — Tun.block_network. PREPARING — MSI скачан, сеть
    блокируется. UNGUARDED — заблокировать её не удалось (error): ставить ли — решает пользователь."""

    def __init__(self, store: Store, post_event: PostEvent, group_port: GroupPort,
                 block: Callable[[], Guard | None]) -> None:
        self._store = store
        self._post_event = post_event
        self._group_port = group_port
        self._block = block
        self._pool = ThreadPool("update", 1, post_event)
        self.version = _current_version()
        self.state = IDLE
        self.release: _Release | None = None
        self.progress = 0.0
        self.error = ""
        self._installer: Path | None = None   # скачанный MSI (READY, UNGUARDED)
        self._guard: Guard | None = None      # сеть заблокирована: MSI ставит консоль обновления
        self._shown = 0.0                    # время последнего события о загрузке
        self._cancelled = threading.Event()   # своё у каждой загрузки: отменённая может ещё ждать сеть
        self._lock = threading.Lock()         # cancel (поток GUI) или конец загрузки (пул): одно из двух

    @staticmethod
    def _culture() -> str:
        """Язык установки, если запущена программа из каталога установки MSI; иначе пусто."""
        folder, culture = winapi.installed()
        exe = Path(sys.executable).resolve().parent
        if not (getattr(sys, "frozen", False) and folder and Path(folder).resolve() == exe):
            return ""
        return culture or "en-US"

    @property
    def busy(self) -> bool:
        return self.state in (CHECKING, DOWNLOADING, PREPARING)

    def due(self) -> bool:
        """Пора автоматической проверки: с последней удачной прошло _PERIOD."""
        return not self.busy and self.state not in (AVAILABLE, READY, UNGUARDED) and \
            time.time() - self._store.update_checked >= _PERIOD

    def check(self, auto: bool = False) -> None:
        """auto — по расписанию: GUI сообщает только о найденной версии."""
        if not self.busy:
            self._set(CHECKING, auto)
            self._pool.submit(self._fetch_latest, auto)

    def _latest(self) -> _Release | None:
        """Последний релиз, при Settings.debug — и pre-release; None — он не новее установленной версии. Не удалось
        узнать — _CHECK_ERRORS."""
        headers = {"Accept": "application/vnd.github+json", "User-Agent": f"XrayHub/{self.version}"}
        culture = self._culture()
        url = _API if self._store.settings.debug else _LATEST
        try:
            release = self._any_way(fetch, url, lambda body, h: _parse_release(body, h, culture), headers)
        except HttpStatus as e:
            if e.status != 404:   # 404 — опубликованных релизов нет
                raise
            release = None
        self._store.update_checked = time.time()
        self._store.save()
        return release if release and _number(release.version) > _number(self.version) else None

    def _fetch_latest(self, auto: bool) -> None:
        try:
            self.release = self._latest()
        except _CHECK_ERRORS as e:
            self.error, self.release = T.update.check_failed.format(error=e), None
            self._set(FAILED, auto)
            return
        self._set(AVAILABLE if self.release else LATEST, auto)

    def download(self) -> None:
        """MSI последнего релиза → _DOWNLOADS, сверка SHA-256; затем READY и install_command."""
        if self.release and self.release.msi and not self.busy:
            self._set(CHECKING)
            self._pool.submit(self._download_latest)

    def _download_latest(self) -> None:
        """С найденной версии мог выйти релиз новее: проверка повторяется. Не удалась (например, лимит запросов API
        GitHub) — скачивается найденная."""
        try:
            self.release = self._latest()
        except _CHECK_ERRORS as e:
            self._post_event(Event.LOG, T.app.log_error + T.update.check_failed.format(error=e))
        release = self.release
        if not release or not release.msi:
            self._set(AVAILABLE if release else LATEST)
            return
        self.progress = 0.0
        self._cancelled = cancelled = threading.Event()
        self._set(DOWNLOADING)
        self._download(release, cancelled)

    def cancel(self) -> None:
        """Отменить загрузку MSI; после неё (PREPARING) — ничего."""
        with self._lock:
            if self.state == DOWNLOADING:
                self._cancelled.set()
                self._set(AVAILABLE)

    def _download(self, release: _Release, cancelled: threading.Event) -> None:
        def on_progress(done: int, total: int) -> None:
            if cancelled.is_set():
                raise _Cancelled
            self._on_progress(done, total)

        shutil.rmtree(_DOWNLOADS, ignore_errors=True)
        path = _DOWNLOADS / release.msi.rsplit("/", 1)[-1]
        got = error = ""
        try:
            _DOWNLOADS.mkdir(parents=True, exist_ok=True)
            got = self._any_way(download, release.msi, path, on_progress,
                                {"User-Agent": f"XrayHub/{self.version}"})
        except _Cancelled:
            pass
        except OSError as e:
            error = T.update.download_failed.format(error=e)
        with self._lock:
            if cancelled.is_set():
                shutil.rmtree(_DOWNLOADS, ignore_errors=True)
                return
            if error:
                self.error = error
                self._set(FAILED)
                return
            if got != release.sha256:
                path.unlink(missing_ok=True)
                self.error, self.release = T.update.bad_hash, None   # файл релиза заменён: нужна новая проверка
                self._set(FAILED)
                return
            self._installer = path
            self._set(PREPARING)
        try:
            self._guard = self._block()
        except OSError as e:
            self.error = T.update.block_failed.format(error=e)
            self._set(UNGUARDED)
            return
        self._set(READY)

    def install_unguarded(self) -> None:
        """Согласие ставить без блокировки сети (UNGUARDED)."""
        if self.state == UNGUARDED:
            self._set(READY)

    def _any_way[R](self, call: Callable[..., R], url: str, *args) -> R:
        return any_way(call, url, *args, group_port=self._group_port,
                       on_fallback=lambda way, errors: self._post_event(
                           Event.LOG, T.update.fallback.format(way=way, errors=errors)))

    def _on_progress(self, done: int, total: int) -> None:
        self.progress = done / total if total else 0.0
        if time.monotonic() - self._shown >= 0.2:
            self._shown = time.monotonic()
            self._post_event(Event.UPDATE, False)

    def install_command(self) -> str:
        """Строка запуска установки скачанного MSI; пусто — не READY. Запускать после выхода из программы
        (winapi.start_detached): MSI заменяет её файлы. Сеть заблокирована — консоль обновления, иначе cmd /c:
        msiexec — полоса прогресса без «Отмена» (/qb-!), AUTOSTART=1 — MSI запустит новую версию. Код выхода не 0
        и не 3010 (нужна перезагрузка) — установка не удалась, откат MSI вернул прежнюю версию: её запускает cmd."""
        if self.state != READY or not self._installer:
            return ""
        if self._guard:
            return updater.command(self._guard, str(self._installer), sys.executable)
        exe = f'start "" "{sys.executable}"'
        return (f'cmd /d /c start "" /wait msiexec /i "{self._installer}" /qb-! /norestart AUTOSTART=1'
                f' & (if errorlevel 1 if not errorlevel 3010 {exe}) & (if errorlevel 3011 {exe})')

    def _set(self, state: str, auto: bool = False) -> None:
        """Ошибка — ещё и строкой «Лога»: в карточке длинный текст обрезан."""
        self.state = state
        if state in (FAILED, UNGUARDED):
            self._post_event(Event.LOG, T.app.log_error + self.error)
        self._post_event(Event.UPDATE, auto)

    def close(self) -> None:
        self._pool.close()
