"""Точка входа: pythonw run.pyw (без консоли) или python run.pyw."""
from __future__ import annotations

import os
import sys
import time

_START = time.time()

from common import applog, autostart, paths, texts, winapi
from common.events import Event
from common.runtime import guard, helper, updater
from common.texts import T
from engine.singbox import host
from engine.status import State, Status

# Посредник sing-box с правами администратора (helper.spawn) — до импорта GUI: ему не нужны slint и psutil.
if _helper := helper.parse(sys.argv):
    host.main(_helper)
    sys.exit(0)
if _guard := guard.parse(sys.argv):       # сторож обновления
    guard.main(_guard)
    sys.exit(0)
if _updater := updater.parse(sys.argv):   # консоль обновления
    updater.main(_updater)
    sys.exit(0)

# Программный отрисовщик Slint — до загрузки slint (docs/gui.md, «Перерисовка»).
os.environ.setdefault("SLINT_BACKEND", "winit-skia-software")

try:  # pythonw не показывает traceback: нет пакета (slint, psutil) — сообщение с текстом ошибки
    import psutil

    from app.controller import Controller
    from app.state.store import Store
    from common import wintray
    from gui.tray import tray_menu
    from gui.window import MainWindow
except ImportError as _e:
    winapi.message_box(T.app.name, str(_e), error=True)
    sys.exit(1)


def _startup_ms() -> int:
    """Windows — с создания процесса (у exe — с загрузчика PyInstaller), включая запуск Python; иначе — с начала
    run.pyw: там create_time неточен на доли секунды (время загрузки ОС в целых секундах)."""
    start = psutil.Process().create_time() if winapi.IS_WINDOWS else _START
    return round((time.time() - start) * 1000)


def _report_tun(report: updater.Report, status: Status) -> None:
    report.send(status.state == State.RUNNING, status.detail if status.state == State.FAILED else "")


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
    if report := updater.Report.from_argv(sys.argv):   # запущена консолью обновления: она ждёт TUN
        ctrl.tun.on_status = lambda s: _report_tun(report, s)
    ctrl.post_event(Event.LOG, T.app.log_file.format(path=store.log))
    win = MainWindow(ctrl)
    try:
        win.attach_tray(wintray.Tray(T.app.name, lambda: tray_menu(ctrl), lambda a: ctrl.post_event(Event.TRAY, a),
                                     str(paths.ASSETS / "xrayhub.ico")))
    except OSError:
        pass  # без трея крестик завершает приложение
    if not (autostart.MINIMIZED in sys.argv and win.tray):
        win.show()
    if store.settings.debug:
        ctrl.post_event(Event.LOG, T.app.startup_time.format(ms=_startup_ms()))
    try:
        win.run()
    finally:
        ctrl.close()
        applog.write(T.app.quit)
    if win.install:  # обновление: MSI заменяет файлы программы, поэтому — после остановки ядер и выхода посредника
        try:
            winapi.start_detached(win.install)
        except OSError as e:
            winapi.message_box(T.app.name, T.update.start_failed.format(error=e), error=True)
            return
        # Сразу: обычный выход ждёт задач пулов (запрос — до десятков секунд), а пока процесс жив, его файлы заняты
        # и запущенная MSI новая версия упрётся в mutex единственного экземпляра. state.json и лог уже записаны.
        os._exit(0)


if __name__ == "__main__":
    _main()
