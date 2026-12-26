"""xrayhub-router (docs/router.md) как программа: запуск, команды и ответы — строки JSON через stdin и stdout."""
from __future__ import annotations

import itertools
import json
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path

from common.runtime.models import Executable
from common.runtime.program import Program
from common.texts import T

_ANSWER_TIMEOUT = 5   # с: ответ на команду
_LAUNCH_TIMEOUT = 15   # с: от запуска до работающего TUN


class RouterError(RuntimeError):
    pass


class Answers:
    """Команды с номером и ответы на них: ask ждёт ответ со своим номером, его отдаёт поток чтения (put)."""

    def __init__(self) -> None:
        self._numbers = itertools.count(1)
        self._waiting: dict[int, Future[dict]] = {}

    def ask(self, send: Callable[[dict], None], command: dict, timeout: float = _ANSWER_TIMEOUT) -> dict:
        """RouterError — команда не выполнена: ответ с ошибкой, его нет за timeout или связь потеряна."""
        n = next(self._numbers)
        answer = self._waiting[n] = Future()
        try:
            send(command | {"n": n})
            reply = answer.result(timeout)
        except TimeoutError as e:
            raise RouterError(T.singbox.no_answer.format(sec=timeout)) from e
        except OSError as e:
            raise RouterError(str(e)) from e
        finally:
            self._waiting.pop(n, None)
        if error := reply.get("error"):
            raise RouterError(error)
        return reply

    def put(self, reply: dict) -> None:
        """Ответ, которого уже не ждут, пропускается."""
        if answer := self._waiting.pop(reply.get("n"), None):
            answer.set_result(reply)

    def fail(self, error: str) -> None:
        """Ответов больше не будет."""
        for n in list(self._waiting):
            self.put({"n": n, "error": error})


class SingBox(Program):
    """Исполняемый файл xrayhub-router: sing-box с правилами XrayHub. Конфиг sing-box — файл, правила — команда apply."""

    def __init__(self, exe: str, on_line: Callable[[str], None] | None = None) -> None:
        super().__init__(Executable(exe, str(Path(exe).parent)), on_line)
        self._on_log = on_line
        self._answers = Answers()
        self._ready: Future[None] = Future()

    def ask(self, command: dict, timeout: float = _ANSWER_TIMEOUT) -> dict:
        """RouterError — команда не выполнена."""
        return self._answers.ask(lambda c: self.write(json.dumps(c, ensure_ascii=False)), command, timeout)

    def apply(self, state: dict, timeout: float = _ANSWER_TIMEOUT) -> None:
        """Правила целиком (engine.routing.plan.router_state). RouterError — не приняты, действуют прежние."""
        self.ask({"cmd": "apply", "state": state}, timeout)

    def start(self, config: Path, state: dict) -> None:
        """Запустить и дождаться работы TUN: правила передаются раньше, чем через него пойдёт трафик. Рабочий каталог —
        каталог конфига: от него пути конфига (cache_file). RouterError — почему не запустился, процесс остановлен."""
        self.stop()
        self._ready = Future()
        config = config.resolve()
        try:
            self.spawn(["run", "-c", str(config), "-D", str(config.parent)], on_answer=self._on_answer)
            self.apply(state, _LAUNCH_TIMEOUT)
            self._ready.result(_LAUNCH_TIMEOUT)
        except TimeoutError as e:
            self.stop()
            raise RouterError(T.singbox.no_answer.format(sec=_LAUNCH_TIMEOUT)) from e
        except (OSError, RouterError) as e:
            self.stop()
            raise RouterError(str(e)) from e

    def _on_answer(self, line: str | None) -> None:
        """Строка stdout: ответ на команду (с номером) или событие; None — процесс завершается."""
        if line is None:
            self.wait_until(lambda: False, 1, 0.02)  # код завершения — чуть позже конца вывода
            self._failed(self.last_lines(8) or T.process.exit_code.format(code=self.returncode))
            return
        try:
            msg = json.loads(line)
        except ValueError:
            return
        if "n" in msg:
            self._answers.put(msg)
        elif msg.get("event") == "ready":
            self._ready.set_result(None)
        elif msg.get("event") == "failed":
            self._failed(msg["error"])
        elif msg.get("event") == "warning" and self._on_log:
            self._on_log(f"WARN {msg['error']}")

    def _failed(self, error: str) -> None:
        self._answers.fail(error)
        if not self._ready.done():
            self._ready.set_exception(RouterError(error))

    def version(self) -> str:
        """Строка с версией sing-box. RuntimeError — не запускается."""
        try:
            r = self.call(["version"])
        except OSError as e:
            raise RuntimeError(T.singbox.not_starting.format(error=e)) from e
        return (r.out.splitlines() or [r.err.strip()])[0]
