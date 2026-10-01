"""Владелец главного окна и трея (макет gui/layout/window.py): события контроллера, тост, копирование."""
from __future__ import annotations

import queue
import sys
import traceback
from dataclasses import dataclass
from types import SimpleNamespace

from app.controller import Controller
from gui.kit.texts import T
from gui.kit.theme import plain
from gui.layout.states import Nav
from gui.present import TONES, core_status
from .log import LogPage


@dataclass
class WindowUi:
    toast: str = ""        # toast() пишет сюда, Toast по таймауту очищает
    toast_tone: str = "error"


class MainWindow:
    def __init__(self, ctrl: Controller) -> None:
        self.ctrl = ctrl
        self.busy: set[str] = set()        # sub_id подписок, которые сейчас обновляются
        self._sys_stats: dict = {}
        self._version = ""
        self.log = LogPage()      # строки лога приходят событиями контроллера
        self._events = {
            "stats": self._on_stats, "log": self.log.append, "error": self._on_error, "info": self._on_info,
            "busy": self._on_busy, "tray": self._on_tray,
        }

    # --- общее для страниц ---

    def toast(self, text: str, tone: str = "error") -> None:
        self.ui.toast, self.ui.toast_tone = text, tone

    def check_xray(self) -> tuple[bool, str]:
        """Проверка xray; версия идёт в строку состояния ядра."""
        ok, msg = self.ctrl.xray_ok()
        self._version = msg if ok else ""
        return ok, msg

    def core_status(self) -> tuple[str, str]:
        """Текст и тон строки ядра."""
        text, color = core_status(self.ctrl, self._sys_stats, self._version)
        return text, TONES[color]

    # --- данные ---

    def get_tray(self) -> SimpleNamespace:
        return SimpleNamespace(core_title=self.core_status()[0].splitlines()[0])

    # --- жизненный цикл ---

    def on_start(self) -> None:
        ok, msg = self.check_xray()
        if not ok:
            self.toast(msg)
            self.manager.switch_to(Nav.settings)
        self.ctrl.sync()

    def on_poll(self) -> bool:
        """События контроллера; данные (группы, порты, пинги, ядро) уже в нём, их показывает перерисовка."""
        got = False
        try:
            for _ in range(500):
                kind, *args = self.ctrl.events.get_nowait()
                got = True
                try:
                    if handler := self._events.get(kind):
                        handler(*args)
                except Exception:  # noqa: BLE001 — опрос не должен останавливаться
                    self._on_crash()
        except queue.Empty:
            pass
        return got

    def on_close(self) -> None:
        if self.manager.tray and self.ctrl.store.settings.close_to_tray:
            self.manager.root.withdraw()
        else:
            self.on_exit()

    # --- колбэки ---

    def on_app_copy(self, text: str) -> None:
        root = self.manager.root
        root.clipboard_clear()
        root.clipboard_append(text)
        self.toast(T.app.copied, "ok")

    def on_show(self) -> None:
        root = self.manager.root
        root.deiconify()
        root.lift()
        root.focus_force()

    def on_start_all(self) -> None:
        self.ctrl.set_all(True)

    def on_stop_all(self) -> None:
        self.ctrl.set_all(False)

    def on_exit(self) -> None:
        self.ctrl.shutdown()
        self.manager.root.destroy()

    # --- события контроллера ---

    def _on_stats(self, sys_stats: dict) -> None:
        self._sys_stats = sys_stats

    def _on_error(self, text: str) -> None:
        self.toast(plain(text))
        self.log.append(T.app.log_error + plain(text))

    def _on_info(self, text: str) -> None:
        self.toast(plain(text), "ok")
        self.log.append(plain(text))

    def _on_busy(self, sub_id: str, busy: bool) -> None:
        (self.busy.add if busy else self.busy.discard)(sub_id)

    def _on_tray(self, action: str) -> None:
        {"show": self.on_show, "start_all": self.on_start_all, "stop_all": self.on_stop_all,
         "exit": self.on_exit}[action]()

    def _on_crash(self) -> None:
        """Исключение обработчика → лог и тост (под pythonw stderr нет)."""
        exc, val, _tb = sys.exc_info()
        text = traceback.format_exc()
        if sys.stderr:
            sys.stderr.write(text)
        self.log.append(T.app.log_crash + text.rstrip())
        self.toast(T.app.crash.format(error=f"{exc.__name__}: {val}"))
