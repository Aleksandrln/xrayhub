"""Диалог архива настроек: что сохранить или загрузить (app/state/archive.py) и файл. Запись и чтение архива —
в пуле окна; загрузка заменяет отмеченные части целиком."""
from __future__ import annotations

from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

from common.events import Event
from app.actions.backup import Restored
from app.state import archive
from common.texts import T
from gui.kit.theme import GREEN, YELLOW

if TYPE_CHECKING:
    from gui.window import MainWindow
    from .layer import Dialogs


def _default_path() -> str:
    docs = Path.home() / "Documents"
    return str((docs if docs.is_dir() else Path.home()) / f"xrayhub-{date.today():%Y-%m-%d}.zip")


def _archive_path(text: str) -> Path:
    """Путь из поля; без расширения — .zip."""
    p = Path(text.strip()).expanduser()
    return p if p.suffix else p.with_suffix(".zip")


def _read_archive(path: Path) -> archive.Archive | str:
    """Архив или текст ошибки (в пуле окна)."""
    try:
        return archive.read(path)
    except (OSError, ValueError) as e:
        return T.backup.read_error.format(error=e)


def _write_archive(path: Path, files: dict[str, bytes]) -> str:
    """"" или текст ошибки (в пуле окна)."""
    try:
        archive.write(path, files)
    except OSError as e:
        return T.backup.write_error.format(error=e)
    return ""


class BackupDialog:
    def __init__(self, win: MainWindow, layer: Dialogs) -> None:
        self._win = win
        self._g = win.ui.Dialogs
        self._layer = layer
        self._for_load = False
        self._last = ""  # путь последнего архива: загрузка предлагает его
        self._on_loaded: Callable[[], None] = lambda: None
        win.bind(self._g, backup_browse=self._on_browse)

    def open(self, load: bool, on_loaded: Callable[[], None]) -> None:
        """load — загрузка: части, которых нет в архиве, неактивны; on_loaded — после загрузки."""
        g = self._g
        self._for_load, self._on_loaded = load, on_loaded
        g.backup_load = load
        g.backup_path = self._last if load else self._last or _default_path()
        g.backup_settings = g.backup_subs = g.backup_servers = g.backup_groups = True
        g.backup_replace_subs, g.backup_replace_groups = False, True
        self._available(None)
        self._layer.open("backup", T.backup.load_title if load else T.backup.save_title,
                         T.backup.load_ok if load else T.backup.save_ok, self._on_ok)
        if load and g.backup_path:
            self._peek()

    def _available(self, found: archive.Archive | None) -> None:
        """Какие части есть в архиве; None — неизвестно (сохранение или архив ещё не прочитан): все."""
        g = self._g
        g.backup_has_settings, g.backup_has_subs, g.backup_has_groups = (
            found is None or p in found.parts for p in archive.PARTS)
        g.backup_has_servers = found is None or found.has_servers

    def _chosen(self) -> set[str]:
        g = self._g
        return {p for p, on in zip(archive.PARTS, (g.backup_settings, g.backup_subs, g.backup_groups)) if on}

    def _peek(self) -> None:
        path = _archive_path(self._g.backup_path)
        self._win.background(lambda: _read_archive(path), lambda found: self._on_read(path, found, False))

    # --- обработчики ---

    def _on_browse(self) -> None:
        title = T.backup.load_title if self._for_load else T.backup.save_title
        filters = [(T.backup.archive, "*.zip"), (T.settings.all_files, "*.*")]
        self._win.pick_file(title, filters, self._on_pick,
                            "" if self._for_load else str(_archive_path(self._g.backup_path or _default_path())))

    def _on_pick(self, path: str) -> None:
        self._g.backup_path = path
        if self._for_load:
            self._peek()

    def _on_ok(self) -> None:
        g = self._g
        if not g.backup_path.strip():
            self._layer.error(T.backup.path_error)
            return
        path, parts = _archive_path(g.backup_path), self._chosen()
        if not parts:
            self._layer.error(T.backup.nothing)
            return
        if self._for_load:
            self._win.background(lambda: _read_archive(path), lambda found: self._on_read(path, found, True))
            return
        files = self._win.ctrl.backup.snapshot(parts, g.backup_servers)
        self._win.background(lambda: _write_archive(path, files), lambda error: self._on_written(path, error))

    def _on_written(self, path: Path, error: str) -> None:
        if error:
            self._layer.error(error)
            return
        self._last = str(path)
        if self._layer.showing() == "backup":
            self._layer.close()
        self._win.toast(T.backup.saved.format(path=path), GREEN)

    def _on_read(self, path: Path, found: archive.Archive | str, apply: bool) -> None:
        """Архив прочитан (в пуле окна); apply — по «Загрузить». Диалог закрыт или путь сменился — итог устарел."""
        if self._layer.showing() != "backup" or _archive_path(self._g.backup_path) != path:
            return
        if isinstance(found, str):
            self._available(None)
            self._layer.error(found)
            return
        self._layer.error("")
        self._available(found)
        g = self._g
        if not apply:  # отмечено то, что есть в архиве
            g.backup_settings, g.backup_subs, g.backup_groups = (p in found.parts for p in archive.PARTS)
            g.backup_servers = found.has_servers
            return
        parts = self._chosen() & found.parts
        if not parts:
            self._layer.error(T.backup.nothing_load)
            return
        self._last = str(path)
        self._layer.close()
        done = self._win.ctrl.backup.restore(found, parts, g.backup_servers and found.has_servers,
                                             g.backup_replace_subs, g.backup_replace_groups)
        self._on_loaded()
        self._toast_result(done, found.skipped)

    def _toast_result(self, done: Restored, skipped: int) -> None:
        """Тост о загрузке; ссылки групп без сервера и пропущенные записи — предупреждение, оно же в лог."""
        names = {archive.SETTINGS: T.backup.settings, archive.SUBS: T.backup.subs, archive.GROUPS: T.backup.groups}
        text = T.backup.loaded.format(parts=", ".join(names[p] for p in done.parts))
        warn = [w.format(n=n) for n, w in ((done.missing, T.backup.missing), (skipped, T.backup.skipped)) if n]
        if warn:
            text = " · ".join([text, *warn])
            self._win.ctrl.post_event(Event.LOG, text)
        self._win.toast(text, YELLOW if warn else GREEN)
