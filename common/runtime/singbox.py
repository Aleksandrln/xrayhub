"""sing-box как программа: проверка и запуск конфига, клиент Clash API."""
from __future__ import annotations

import http.client
import json
from pathlib import Path
from typing import Callable

from .models import Executable
from .program import Program


class ClashError(RuntimeError):
    pass


class ClashApi:
    """Clash API sing-box на 127.0.0.1 (Authorization: Bearer <secret>). http.client, а не urllib:
    urllib учитывает системный прокси и может отправить запрос к localhost мимо sing-box."""

    def __init__(self, port: int, secret: str) -> None:
        self._port, self._headers = port, {"Authorization": f"Bearer {secret}"}

    def _request(self, method: str, path: str) -> dict:
        conn = http.client.HTTPConnection("127.0.0.1", self._port, timeout=3)
        try:
            conn.request(method, path, headers=self._headers)
            r = conn.getresponse()
            body = r.read()
        except OSError as e:
            raise ClashError(f"{method} {path}: {e}") from e
        finally:
            conn.close()
        if r.status >= 300:
            raise ClashError(f"{method} {path}: HTTP {r.status} {body[:200].decode(errors='replace')}")
        try:
            return json.loads(body) if body else {}
        except json.JSONDecodeError as e:
            raise ClashError(f"{method} {path}: {e}") from e

    def connections(self) -> dict:
        """{"uploadTotal", "downloadTotal", "connections": [{id, metadata, upload, download, rule, chains}]}"""
        return self._request("GET", "/connections")

    def close(self, conn_id: str = "") -> None:
        """Разорвать соединение; без id — все."""
        self._request("DELETE", f"/connections/{conn_id}" if conn_id else "/connections")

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
        """'' — конфиг валиден, иначе текст ошибки. OSError — sing-box не запускается."""
        r = self.call(["check", "--disable-color", "-c", str(config)], timeout=20)
        return "" if r.code == 0 else (r.out + r.err).strip() or f"код {r.code}"

    def start(self, config: Path, api_port: int, secret: str) -> None:
        """OSError — не удалось запустить."""
        self.api = ClashApi(api_port, secret)
        self.spawn(["run", "--disable-color", "-c", str(config)])

    def wait_api(self, timeout: float) -> bool:
        """False — Clash API не ответил за timeout или sing-box завершился."""
        return self.api is not None and self.wait_until(self.api.ready, timeout)

    def version(self) -> str:
        try:
            r = self.call(["version"])
        except OSError as e:
            raise RuntimeError(f"sing-box не запускается: {e}") from e
        return (r.out.splitlines() or [r.err.strip()])[0]
