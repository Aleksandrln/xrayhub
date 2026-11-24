"""Обновление программы: последний релиз GitHub, MSI языка установки со сверкой SHA-256, установка поверх (msiexec).
Запросы — через порт работающей группы, не вышло — напрямую."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from common import paths, winapi
from common.events import Event
from common.fetch import HttpStatus, download, fetch
from common.texts import T
from common.threads import ThreadPool
from app.state.store import Store

if TYPE_CHECKING:
    from email.message import Message

    from app.controller import PostEvent

REPO = "AleksandrLn/XrayHub"   # GitHub: релизы и исходный код («О программе»)
_API = f"https://api.github.com/repos/{REPO}/releases/latest"  # без черновиков и pre-release
_PERIOD = 24 * 3600                           # с: автоматическая проверка — не чаще
_DOWNLOADS = Path(tempfile.gettempdir()) / "XrayHub-update"
_VERSION_FILE = paths.CONFIG / "version.txt"

IDLE, CHECKING, LATEST, AVAILABLE, DOWNLOADING, READY, FAILED = \
    "", "checking", "latest", "available", "downloading", "ready", "failed"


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


def _parse_release(body: str, _headers: Message, culture: str) -> _Release:
    """Ответ releases/latest → _Release. culture — язык установки MSI (ru-RU, en-US); пусто — копия не из MSI.
    MSI — XrayHub-<версия>-<culture>.msi, нет такого — en-US."""
    d = json.loads(body)
    version = str(d.get("tag_name", "")).lstrip("vV")
    release = _Release(version, str(d.get("html_url", "")))
    if not culture:
        return release
    assets = {a.get("name"): a for a in d.get("assets", [])}
    asset = assets.get(f"XrayHub-{version}-{culture}.msi") or assets.get(f"XrayHub-{version}-en-US.msi")
    digest = str(asset.get("digest") or "") if asset else ""
    if not digest.startswith("sha256:"):
        return release
    return _Release(version, release.page, str(asset["browser_download_url"]), digest.removeprefix("sha256:"))


class Updates:
    """Состояние — state (IDLE … FAILED), release, progress (0–1), error; изменение — событие update(auto).
    group_port() — порт работающей группы, 0 — нет такой."""

    def __init__(self, store: Store, post_event: PostEvent, group_port: Callable[[], int]) -> None:
        self._store = store
        self._post_event = post_event
        self._group_port = group_port
        self._pool = ThreadPool("update", 1, post_event)
        self.version = _current_version()
        self.state = IDLE
        self.release: _Release | None = None
        self.progress = 0.0
        self.error = ""
        self._installer: Path | None = None   # скачанный MSI (READY)
        self._shown = 0.0                    # время последнего события о загрузке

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
        return self.state in (CHECKING, DOWNLOADING)

    def due(self) -> bool:
        """Пора автоматической проверки: с последней удачной прошло _PERIOD."""
        return not self.busy and self.state not in (AVAILABLE, READY) and \
            time.time() - self._store.update_checked >= _PERIOD

    def check(self, auto: bool = False) -> None:
        """auto — по расписанию: GUI сообщает только о найденной версии."""
        if not self.busy:
            self._set(CHECKING, auto)
            self._pool.submit(self._fetch_latest, auto)

    def _fetch_latest(self, auto: bool) -> None:
        headers = {"Accept": "application/vnd.github+json", "User-Agent": f"XrayHub/{self.version}"}
        culture = self._culture()
        try:
            release = self._via_group(fetch, _API, lambda body, h: _parse_release(body, h, culture), headers)
        except HttpStatus as e:
            if e.status != 404:   # 404 — опубликованных релизов нет
                return self._check_failed(e, auto)
            release = None
        except (OSError, ValueError, KeyError, TypeError) as e:
            return self._check_failed(e, auto)
        self._store.update_checked = time.time()
        self._store.save()
        newer = release is not None and _number(release.version) > _number(self.version)
        self.release = release if newer else None
        self._set(AVAILABLE if newer else LATEST, auto)

    def _check_failed(self, e: Exception, auto: bool) -> None:
        self.error, self.release = T.update.check_failed.format(error=e), None
        self._set(FAILED, auto)

    def download(self) -> None:
        """MSI найденной версии → _DOWNLOADS, сверка SHA-256; затем READY и install_command."""
        if self.release and self.release.msi and not self.busy:
            self.progress = 0.0
            self._set(DOWNLOADING)
            self._pool.submit(self._download, self.release)

    def _download(self, release: _Release) -> None:
        shutil.rmtree(_DOWNLOADS, ignore_errors=True)
        path = _DOWNLOADS / release.msi.rsplit("/", 1)[-1]
        try:
            _DOWNLOADS.mkdir(parents=True, exist_ok=True)
            got = self._via_group(download, release.msi, path, self._on_progress,
                                  {"User-Agent": f"XrayHub/{self.version}"})
        except OSError as e:
            self.error = T.update.download_failed.format(error=e)
            self._set(FAILED)
            return
        if got != release.sha256:
            path.unlink(missing_ok=True)
            self.error = T.update.bad_hash
            self._set(FAILED)
            return
        self._installer = path
        self._set(READY)

    def _via_group[R](self, call: Callable[..., R], *args) -> R:
        """call(*args, port=порт группы); нет связи (OSError) — строка «Лога» и call(*args) напрямую.
        Ответ с кодом (HttpStatus) — без повтора: напрямую сервер ответит так же."""
        if port := self._group_port():
            try:
                return call(*args, port=port)
            except HttpStatus:
                raise
            except OSError as e:
                self._post_event(Event.LOG, T.update.direct.format(port=port, error=e))
        return call(*args)

    def _on_progress(self, done: int, total: int) -> None:
        self.progress = done / total if total else 0.0
        if time.monotonic() - self._shown >= 0.2:
            self._shown = time.monotonic()
            self._post_event(Event.UPDATE, False)

    def install_command(self) -> list[str]:
        """msiexec для скачанного MSI: установка с полосой прогресса, AUTOSTART=1 — MSI запустит новую версию.
        Запускать после выхода из программы (winapi.start_detached): MSI заменяет её файлы."""
        if self.state != READY or not self._installer:
            return []
        return ["msiexec", "/i", str(self._installer), "/passive", "/norestart", "AUTOSTART=1"]

    def _set(self, state: str, auto: bool = False) -> None:
        """Ошибка — ещё и строкой «Лога»: в карточке длинный текст обрезан."""
        self.state = state
        if state == FAILED:
            self._post_event(Event.LOG, self.error)
        self._post_event(Event.UPDATE, auto)

    def close(self) -> None:
        self._pool.close()
