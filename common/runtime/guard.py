"""Сторож обновления: держит блокировку сети (common/wfp.py), пока MSI заменяет файлы программы и TUN нет.

Процесс с правами администратора: `XrayHub.exe --update-guard <JSON>`. Запускает его тот, у кого эти права уже есть, —
посредник sing-box (engine/singbox/remote.py) или сама программа, без нового запроса UAC. Работает из копии программы:
каталог установки должен быть свободен. Копия — в Program Files: без прав администратора её не подменить.

Сторож включает блокировку, сообщает программе свой порт и ждёт консоль обновления (updater.py). Блокировка
держится, пока открыто соединение с консолью."""
from __future__ import annotations

import contextlib
import json
import secrets
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from common import loopback, wfp, winapi

_GUARD_FLAG = "--update-guard"
_FOLDER = "XrayHub-update"
_START_TIMEOUT = 120     # с: копирование программы и запуск сторожа
_CONSOLE_TIMEOUT = 60    # с: выход программы и запуск консоли; не дождался — блокировка снимается


@dataclass(frozen=True)
class Args:
    port: int          # 127.0.0.1:<порт> — программа ждёт ответа сторожа
    token: str         # первое сообщение в обе стороны: подключение — от своих
    cores: list[str]   # exe ядер: им сеть разрешена
    app: str           # exe установленной программы


@dataclass(frozen=True)
class Guard:
    """Работающий сторож: сеть заблокирована."""
    port: int    # ждёт консоль обновления
    token: str
    exe: str     # копия программы, из неё запускается и консоль


def parse(argv: list[str]) -> Args | None:
    """Аргументы сторожа; None — запущен не сторож."""
    return Args(**json.loads(argv[argv.index(_GUARD_FLAG) + 1])) if _GUARD_FLAG in argv else None


def _answer(args: Args, **data: object) -> None:
    link = loopback.JsonLines(loopback.connect(args.port, timeout=10))
    try:
        link.send({"token": args.token, **data})
    finally:
        link.close()


def _copy() -> str:
    """Копия exe и _internal в Program Files; путь exe."""
    source, target = Path(sys.executable).resolve(), Path(winapi.program_files()) / _FOLDER
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(source.parent / "_internal", target / "_internal")
    return str(shutil.copy(source, target))


def _remove_copy() -> None:
    """Каталог копии удаляет cmd: пока сторож и консоль не вышли, их файлы заняты. Пути — полные: у cmd права
    администратора, а поиск программы начинается с текущего каталога. Консоль — скрытая, а не никакой: без неё ping
    завершается сразу и пауз между попытками нет."""
    system, folder = winapi.system_dir(), Path(sys.executable).resolve().parent
    if folder.name == _FOLDER:
        with contextlib.suppress(OSError):
            subprocess.Popen(f'"{system}\\cmd.exe" /d /c "for /l %i in (1,1,30) do @if exist "{folder}" '
                             f'(rd /s /q "{folder}" & "{system}\\ping.exe" -n 2 127.0.0.1)"',
                             cwd=system, creationflags=winapi.CREATE_NO_WINDOW, close_fds=True)


def start(args: Args) -> None:
    """Запустить сторожа; вызывать с правами администратора. Ошибку получит prepare."""
    try:
        winapi.start_detached(subprocess.list2cmdline([_copy(), _GUARD_FLAG, json.dumps(asdict(args))]),
                              winapi.system_dir())
    except OSError as e:   # shutil.Error — тоже OSError
        with contextlib.suppress(OSError):
            _answer(args, error=str(e))


def prepare(launch: Callable[[Args], None], cores: list[str]) -> Guard:
    """Заблокировать сеть: launch передаёт Args в start (процессу с правами администратора). Возврат — блокировка уже
    действует. OSError — не вышло, сеть не заблокирована."""
    token = secrets.token_hex(16)
    with loopback.listen() as srv:
        srv.settimeout(_START_TIMEOUT)
        launch(Args(srv.getsockname()[1], token, cores, sys.executable))
        link, answer = loopback.accept(srv, token)
        link.close()
    if error := answer.get("error"):
        raise OSError(error)
    return Guard(answer["port"], token, answer["exe"])


def main(args: Args) -> None:
    """Точка входа сторожа."""
    handle = 0
    try:
        with loopback.listen() as srv:
            srv.settimeout(_CONSOLE_TIMEOUT)
            try:
                handle = wfp.block(args.cores, args.app)
            except OSError as e:
                _answer(args, error=str(e))
                return
            _answer(args, port=srv.getsockname()[1], exe=sys.executable)
            link, _ = loopback.accept(srv, args.token)
        try:
            while link.recv() is not None:
                pass
        finally:
            link.close()
    except (OSError, ValueError):
        pass  # программа или консоль пропали — снять блокировку
    finally:
        wfp.release(handle)
        _remove_copy()
