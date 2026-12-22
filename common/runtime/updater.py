"""Консоль обновления: ставит MSI, пока сторож (guard.py) держит блокировку сети, и запускает новую версию.

Процесс без прав администратора: `XrayHub.exe --update-console <JSON>` из копии программы. MSI ставится для текущего
пользователя, а у процесса с правами администратора это может быть другая учётная запись.

Блокировка снимается, когда консоль закрывает соединение со сторожем: новая версия запустила TUN, пользователь выбрал
«Разблокировать» или закрыл окно. Состояние TUN программа, запущенная с `--updated <JSON>`, сообщает через Report.
Этот аргумент новая версия получает от прежней: его формат не менять."""
from __future__ import annotations

import contextlib
import json
import secrets
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Protocol

from common import loopback, texts, winapi
from common.texts import T
from .guard import Guard

_CONSOLE_FLAG = "--update-console"
_UPDATED_FLAG = "--updated"
_INSTALLED = (0, 3010)   # коды msiexec: установлено, 3010 — нужна перезагрузка
_KEY_POLL = 0.1              # с
_FREE_TIMEOUT = 10       # с: выход прежнего процесса программы и её посредника
_TUN_TIMEOUT = 90        # с: запуск новой версии и ответ на UAC; дальше — меню, ожидание продолжается


@dataclass(frozen=True)
class Args:
    msi: str
    exe: str     # установленная программа: её заменяет MSI
    port: int    # сторож
    token: str
    lang: str


type _Step = Callable[[], _Step | None]   # шаг обновления → следующий; None — конец, блокировка снимается


def parse(argv: list[str]) -> Args | None:
    """Аргументы консоли; None — запущена не консоль."""
    return Args(**json.loads(argv[argv.index(_CONSOLE_FLAG) + 1])) if _CONSOLE_FLAG in argv else None


def command(guard: Guard, msi: str, exe: str) -> str:
    """Строка запуска консоли (winapi.start_detached)."""
    args = Args(msi, exe, guard.port, guard.token, texts.current())
    return subprocess.list2cmdline([guard.exe, _CONSOLE_FLAG, json.dumps(asdict(args))])


class Report:
    """Состояние TUN новой версии → консоль обновления."""

    def __init__(self, port: int, token: str) -> None:
        self._link = loopback.JsonLines(loopback.connect(port, timeout=5))
        self._link.send({"token": token})

    @classmethod
    def from_argv(cls, argv: list[str]) -> Report | None:
        """None — программу запустила не консоль обновления или консоль уже закрыта."""
        if _UPDATED_FLAG not in argv:
            return None
        try:
            return cls(**json.loads(argv[argv.index(_UPDATED_FLAG) + 1]))
        except (OSError, ValueError, TypeError, IndexError):
            return None

    def send(self, running: bool, error: str) -> None:
        """error — почему TUN не запущен; пусто — ещё запускается."""
        with contextlib.suppress(OSError, ValueError):   # консоль уже закрыта
            self._link.send({"running": running, "error": error})


def _wait_free(exe: str) -> None:
    """Дождаться выхода программы и посредника: пока процесс жив, его exe не открыть на запись. Не вышли — msiexec
    сообщит сам."""
    deadline = time.monotonic() + _FREE_TIMEOUT
    while time.monotonic() < deadline:
        try:
            with open(exe, "r+b"):
                return
        except FileNotFoundError:
            return
        except OSError:
            time.sleep(_KEY_POLL)


class _App:
    """Запущенная программа и состояние её TUN."""

    def __init__(self, exe: str) -> None:
        self.running, self.error = False, ""
        self._srv = loopback.listen()
        token = secrets.token_hex(16)
        try:
            self._popen = subprocess.Popen(
                [exe, _UPDATED_FLAG, json.dumps({"port": self._srv.getsockname()[1], "token": token})],
                cwd=Path(exe).parent, close_fds=True)
        except OSError:
            self._srv.close()
            raise
        threading.Thread(target=self._read, args=(token,), name="updated-app", daemon=True).start()

    @property
    def exited(self) -> bool:
        return self._popen.poll() is not None

    def close(self) -> None:
        """Завершить программу: второй экземпляр не запустится."""
        self._srv.close()
        if not self.exited:
            self._popen.terminate()
            self._popen.wait()

    def _read(self, token: str) -> None:
        try:
            link, _ = loopback.accept(self._srv, token)
            for msg in link:
                self.running, self.error = msg["running"], msg["error"]
        except (OSError, ValueError, KeyError):
            pass  # программа завершилась — exited


class _Console(Protocol):
    def say(self, text: str) -> None: ...

    def key(self) -> str: ...


class _Window:
    """Окно консоли Windows."""

    def __init__(self) -> None:
        self._out = winapi.open_console(T.updater.title)

    def say(self, text: str) -> None:
        self._out.write(text + "\n")
        self._out.flush()

    def key(self) -> str:
        """Нажатая клавиша; '' — нет."""
        return winapi.console_key()


class _Update:
    def __init__(self, args: Args, console: _Console) -> None:
        self._args, self._screen = args, console
        self._app: _App | None = None

    def run(self) -> None:
        self._screen.say(T.updater.blocked)
        step: _Step | None = self._install
        while step:
            step = step()

    def _install(self) -> _Step | None:
        log = Path(self._args.msi).with_suffix(".log")
        self._screen.say(T.updater.installing)
        self._close_app()
        _wait_free(self._args.exe)
        code = winapi.install_msi(self._args.msi, str(log))
        if code in _INSTALLED:
            return self._launch
        return self._ask(T.updater.install_failed.format(code=code, log=log),
                         [(T.updater.start_old, self._launch), (T.updater.install_again, self._install)])

    def _launch(self) -> _Step | None:
        self._screen.say(T.updater.starting)
        self._close_app()
        _wait_free(self._args.exe)
        try:
            self._app = _App(self._args.exe)
        except OSError as e:
            return self._ask(T.updater.start_failed.format(error=e), self._after_install())
        return self._wait

    def _after_install(self) -> list[tuple[str, _Step]]:
        return [(T.updater.start_again, self._launch), (T.updater.install_again, self._install)]

    def _close_app(self) -> None:
        if self._app:
            self._app.close()
            self._app = None

    def _wait(self) -> _Step | None:
        """TUN новой версии: запущен — конец, иначе — меню."""
        deadline = time.monotonic() + _TUN_TIMEOUT
        while not self._app.running:
            if self._app.exited:
                return self._ask(T.updater.app_exited, self._after_install())
            if self._app.error:
                return self._ask(T.updater.tun_failed.format(error=self._app.error), self._after_install())
            if time.monotonic() > deadline:
                return self._ask(T.updater.tun_slow, self._after_install())
            time.sleep(_KEY_POLL)
        return self._done()

    def _done(self) -> None:
        self._screen.say(T.updater.done)

    def _ask(self, problem: str, choices: list[tuple[str, _Step]]) -> _Step | None:
        """Меню; последний пункт — разблокировать сеть. TUN запустился, пока меню открыто (sing-box перезапустился,
        пользователь включил маршрутизацию в окне программы), — конец без ответа."""
        items = [*choices, (T.updater.unblock, lambda: None)]
        self._screen.say("\n".join(["", problem, T.updater.still_blocked,
                                     *(f"  {i} — {text}" for i, (text, _) in enumerate(items, 1))]))
        while not (self._app and self._app.running):
            key = self._screen.key()
            if key.isdecimal() and 0 < int(key) <= len(items):
                return items[int(key) - 1][1]
            time.sleep(_KEY_POLL)
        return self._done()


def main(args: Args) -> None:
    """Точка входа консоли."""
    texts.use(args.lang)
    console = _Window()
    link = loopback.JsonLines(loopback.connect(args.port, timeout=10))
    try:
        link.send({"token": args.token})
        _Update(args, console).run()
    finally:
        link.close()
