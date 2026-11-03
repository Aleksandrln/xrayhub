"""sing-box как программа: проверка и запуск конфига, клиент Clash API."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

from common import loopback
from common.runtime.models import Executable
from common.runtime.program import Program
from common.texts import T


class ClashError(RuntimeError):
    pass


class ClashApi:
    """Clash API sing-box на 127.0.0.1 (Authorization: Bearer <secret>)."""

    def __init__(self, port: int, secret: str) -> None:
        self._port, self._headers = port, {"Authorization": f"Bearer {secret}"}

    def _request(self, method: str, path: str, payload: dict | None = None) -> dict:
        data = json.dumps(payload).encode() if payload is not None else None
        try:
            status, body = loopback.http_request(self._port, method, path, self._headers, body=data)
        except OSError as e:
            raise ClashError(f"{method} {path}: {e}") from e
        if status >= 300:
            raise ClashError(f"{method} {path}: HTTP {status} {body[:200].decode(errors='replace')}")
        try:
            return json.loads(body) if body else {}
        except json.JSONDecodeError as e:
            raise ClashError(f"{method} {path}: {e}") from e

    def connections(self) -> dict:
        """{"uploadTotal", "downloadTotal", "connections": [{id, metadata, upload, download, rule, chains}]}"""
        return self._request("GET", "/connections")

    def disconnect(self, conn_id: str = "") -> None:
        """Разорвать соединение; без id — все."""
        self._request("DELETE", f"/connections/{conn_id}" if conn_id else "/connections")

    def select(self, selector: str, outbound: str) -> None:
        """Выбор outbound selector (открытые соединения остаются на прежнем: interrupt_exist_connections false)."""
        self._request("PUT", f"/proxies/{selector}", {"name": outbound})

    def ready(self) -> bool:
        try:
            self._request("GET", "/version")
            return True
        except ClashError:
            return False


class SingBox(Program):
    """Исполняемый файл sing-box. Конфиг — файл: его же проверяет `check`."""

    def __init__(self, exe: str, on_line: Callable[[str], None] | None = None) -> None:
        super().__init__(Executable(exe, str(Path(exe).parent)), on_line)
        self.api: ClashApi | None = None

    def check(self, config: Path) -> str:
        """'' — конфиг валиден, иначе текст ошибки. Каталог — как у start: относительные пути (rule-set) от него.
        OSError — sing-box не запускается."""
        config = config.resolve()
        r = self.call(["check", "--disable-color", "-c", str(config), "-D", str(config.parent)], timeout=20)
        return "" if r.code == 0 else (r.out + r.err).strip() or T.process.exit_code.format(code=r.code)

    def start(self, config: Path, api_port: int, secret: str) -> None:
        """Рабочий каталог — каталог конфига: относительные пути конфига (cache_file, rule-set) — от него.
        OSError — не удалось запустить."""
        self.api = ClashApi(api_port, secret)
        config = config.resolve()
        self.spawn(["run", "--disable-color", "-c", str(config), "-D", str(config.parent)])

    def wait_api(self, timeout: float) -> bool:
        """False — Clash API не ответил за timeout или sing-box завершился."""
        return self.api is not None and self.wait_until(self.api.ready, timeout)

    def version(self) -> str:
        try:
            r = self.call(["version"])
        except OSError as e:
            raise RuntimeError(T.singbox.not_starting.format(error=e)) from e
        return (r.out.splitlines() or [r.err.strip()])[0]
