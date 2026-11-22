"""xray как программа: запуск с конфигом через stdin и клиент его API."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Callable

from common import loopback
from common.runtime.models import Executable
from common.runtime.program import Program
from common.texts import T


_STAMP = re.compile(r"^\d{4}/\d\d/\d\d \d\d:\d\d:\d\d(\.\d+)? ")  # время xray: в файле лога своё


class ApiError(RuntimeError):
    pass


def log_line(prefix: str, line: str) -> str:
    """Строка вывода xray для «Лога»: с префиксом, без своего времени."""
    return prefix + _STAMP.sub("", line, count=1)


class _XrayApi:
    """Клиент gRPC API xray через `xray api …` (JSON → protobuf делает сам xray)."""

    def __init__(self, program: Program, port: int) -> None:
        self._program, self._addr = program, loopback.addr(port)

    def _call(self, cmd: str, *args: str, payload: dict | None = None) -> str:
        argv = ["api", cmd, "-s", self._addr, *args]
        if payload is not None:
            argv.append("stdin:")
        try:
            r = self._program.call(argv, json.dumps(payload).encode() if payload is not None else None, timeout=5)
        except OSError as e:
            raise ApiError(f"{cmd}: {e}") from e
        if r.code != 0:
            raise ApiError(f"{cmd}: {(r.out + r.err).strip()}")
        return r.out

    def _json(self, cmd: str) -> dict:
        try:
            return json.loads(self._call(cmd) or "{}")
        except json.JSONDecodeError as e:
            raise ApiError(f"{cmd}: {e}") from e

    def _users_call(self, cmd: str, *args: str, payload: dict | None = None, done: str) -> None:
        """adu и rmu завершаются с кодом 0 и при ошибке: она — строкой «rpc error» в выводе. done — ошибка, которая
        означает, что нужное уже сделано (пользователь уже есть, уже удалён)."""
        out = self._call(cmd, *args, payload=payload)
        errors = [ln for ln in out.splitlines() if "rpc error" in ln and done not in ln]
        if errors:
            raise ApiError(f"{cmd}: {errors[0].strip()}")

    def add_users(self, inbound: dict) -> None:
        """Учётные записи inbound["settings"]["clients"] — во вход с тегом inbound["tag"]. xray собирает inbound
        целиком, поэтому нужны и порт, и адрес."""
        self._users_call("adu", payload={"inbounds": [inbound]}, done="already exists")

    def remove_users(self, tag: str, emails: list[str]) -> None:
        if emails:
            self._users_call("rmu", f"-tag={tag}", *emails, done="not found")

    def add_outbounds(self, obs: list[dict]) -> None:
        if obs:
            self._call("ado", payload={"outbounds": obs})

    def remove_outbounds(self, tags: list[str]) -> None:
        if tags:
            self._call("rmo", *tags)

    def set_routing(self, routing: dict) -> None:
        """Заменить все правила и балансировщики одним вызовом (adrules без -append)."""
        self._call("adrules", payload=routing)

    def stats(self) -> dict[str, int]:
        return {s["name"]: int(s.get("value", 0)) for s in self._json("statsquery").get("stat", [])}

    def sys_stats(self) -> dict:
        return self._json("statssys")

    def ready(self) -> bool:
        try:
            self.sys_stats()
            return True
        except ApiError:
            return False


def start_error(e: OSError) -> str:
    """Почему Xray.start не запустил процесс."""
    if isinstance(e, FileNotFoundError):
        return T.xray.not_found
    return T.xray.start_failed.format(error=e)


class Xray(Program):
    """Исполняемый файл xray. Конфиг передаётся через stdin и на диск не пишется."""

    def __init__(self, exe: str, on_line: Callable[[str], None] | None = None) -> None:
        folder = str(Path(exe).parent)  # geoip.dat / geosite.dat лежат рядом с xray
        super().__init__(Executable(exe, folder, dict(os.environ, XRAY_LOCATION_ASSET=folder)), on_line)
        self.api: _XrayApi | None = None

    def start(self, config: dict, api_port: int | None = None) -> None:
        """api_port — порт API из config; без него `api` = None. OSError — не удалось запустить."""
        self.api = _XrayApi(self, api_port) if api_port else None
        self.spawn(["run", "-format", "json", "-c", "stdin:"], json.dumps(config).encode())

    def wait_api(self, timeout: float) -> bool:
        """False — API не ответил за timeout или xray завершился."""
        return self.api is not None and self.wait_until(self.api.ready, timeout)

    def version(self) -> str:
        try:
            r = self.call(["version"])
        except OSError as e:
            raise RuntimeError(T.xray.not_starting.format(error=e)) from e
        return (r.out.splitlines() or [r.err.strip()])[0]
