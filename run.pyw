"""Точка входа: pythonw run.pyw (без консоли) или python run.pyw."""
from __future__ import annotations

import sys
from pathlib import Path

from common import applog, texts, winapi
from common.events import Event
from common.runtime import helper
from common.texts import T
from engine.singbox import host

# Посредник sing-box с правами администратора (helper.spawn) — до импорта GUI: ему не нужны slint и psutil.
if _helper := helper.parse(sys.argv):
    host.main(_helper)
    sys.exit(0)

try:  # pythonw не показывает traceback: нет пакета (slint, psutil) — сообщение с текстом ошибки
    from app.controller import Controller
    from app.state.store import Store
    from common import wintray
    from gui.tray import tray_menu
    from gui.window import MainWindow
except ImportError as _e:
    winapi.message_box(T.app.name, str(_e), error=True)
    sys.exit(1)

_ASSETS = Path(__file__).resolve().parent / "assets"


def _main() -> None:
    if not winapi.acquire_single_instance("XrayHub"):
        winapi.message_box(T.app.name, T.app.running)
        sys.exit(0)
    if not getattr(sys, "frozen", False):  # в exe значок панели задач — из самого exe
        winapi.set_app_id("XrayHub")

    store = Store()
    applog.start(store.log)
    try:
        store.load()
    except (OSError, ValueError, TypeError) as e:
        winapi.message_box(T.app.name, T.app.state_unreadable.format(path=store.path, error=e), error=True)
    texts.use(store.settings.language)
    ctrl = Controller(store)
    ctrl.post_event(Event.LOG, T.app.log_file.format(path=store.log))
    win = MainWindow(ctrl)
    try:
        win.attach_tray(wintray.Tray(T.app.name, lambda: tray_menu(ctrl), lambda a: ctrl.post_event(Event.TRAY, a),
                                     str(_ASSETS / "xrayhub.ico")))
    except OSError:
        pass  # без трея крестик завершает приложение
    if not ("--minimized" in sys.argv and win.tray):
        win.show()
    try:
        win.run()
    finally:
        ctrl.close()
        applog.write(T.app.quit)
    if win.install:  # обновление: MSI заменяет файлы программы, поэтому — после остановки ядер и посредника
        try:
            winapi.start_detached(win.install)
        except OSError as e:
            winapi.message_box(T.app.name, T.update.start_failed.format(error=e), error=True)


if __name__ == "__main__":
    _main()
