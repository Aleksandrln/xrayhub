"""Главное окно: разметка Slint, навигация, строка состояния, события контроллера, тосты, меню, трей."""
from __future__ import annotations

import queue
import sys
import traceback
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import slint

from app.controller import Controller
from app.services import updates
from common import paths, winapi
from common.events import Event
from common.threads import ThreadPool
from engine.status import GroupStats
from .dialogs.layer import Dialogs
from .kit import ui
from .kit.menu import MenuHead, MenuItem
from common.texts import T
from .kit.theme import ACCENT, GREEN, RED, plain
from .menu_layer import MenuLayer
from .notice import DownAlerts
from .side import SideList
from .pages.about import AboutPage
from .pages.connections import ConnectionsPage
from .pages.groups.panel import GroupsPanel
from .pages.groups.shared import warn_group_off
from .pages.log import LogPage
from .pages.rules import RulesPage
from .pages.servers import ServersPage
from .pages.settings import SettingsPage
from .present import core_status, group_title, silent_groups, tun_status

_UI = Path(__file__).resolve().parent / "ui" / "app.slint"
_POLL = timedelta(milliseconds=100)
_TOAST = timedelta(seconds=6)


class MainWindow:
    def __init__(self, ctrl: Controller) -> None:
        self.ctrl = ctrl
        self.tray = None
        module = ui.load(_UI)
        self.ui = module.MainWindow()
        self.visible = False
        self._quitting = False
        self.install = ""  # строка запуска установки обновления: run.pyw запускает её после выхода
        self._sys_stats: dict = {}
        self._tray_tip = ""
        self._calls: queue.Queue[tuple[Callable, object]] = queue.Queue()  # результаты фоновых действий окна
        self._pool = ThreadPool("gui", 1, ctrl.post_event)    # фоновые действия окна: снимок процессов
        self._dialogs = ThreadPool("pick", 1, ctrl.post_event)  # диалоги выбора файла — по одному
        self._toast_timer = slint.Timer()
        self._toast_action: Callable[[], None] | None = None
        self._alerts = DownAlerts(self, module)
        # Обработчики событий только ставят обновления в очередь: сотня пингов за такт — одна перерисовка.
        self._redraw = ui.Batch(self._report)
        self._events = {e: getattr(self, f"_on_{e}") for e in Event}
        self.side = SideList(self)
        self._menu = MenuLayer(self)
        self.dialogs = Dialogs(self)
        self.servers = ServersPage(self)
        self.groups = GroupsPanel(self)
        self._rules = RulesPage(self)
        self._conns = ConnectionsPage(self)
        self._log = LogPage(self)
        self._settings = SettingsPage(self)
        self._about = AboutPage(self)
        self.ui.Status.sites = ctrl.store.settings.debug
        self.bind(self.ui.Status, nav=self._on_nav, restart_core=self._on_restart_core,
                  routing_changed=self.on_set_routing, toast_act=self._on_toast_act)
        self.servers.rebuild()
        self.groups.refresh()
        self._rules.refresh()
        self._show_tun()
        self._poll = slint.Timer()
        self._poll.start(slint.TimerMode.Repeated, _POLL, self._on_poll)
        slint.Timer.single_shot(timedelta(milliseconds=300), self._on_startup)

    # --- общее для страниц ---

    def bind(self, target, **handlers: Callable) -> None:
        """Колбэки глобала или компонента Slint. Исключение обработчика → лог и тост, а не только stderr."""
        for name, handler in handlers.items():
            setattr(target, name, self._guard(handler))

    def _guard(self, handler: Callable) -> Callable:
        def call(*args):
            try:
                return handler(*args)
            except Exception as e:  # noqa: BLE001 — сбой обработчика не должен ронять приложение
                self._report(e)
        return call

    def _report(self, e: BaseException) -> None:
        """Исключение в обработчике → лог (и файл лога) и тост; с консолью — ещё в неё."""
        text = "".join(traceback.format_exception(e))
        if sys.__stderr__:
            sys.__stderr__.write(text)
        try:
            self._log.append(T.app.log_crash + text.rstrip())
            self.toast(T.app.crash.format(error=f"{type(e).__name__}: {e}"))
        except Exception:  # noqa: BLE001 — окно уже разрушено
            pass

    def later(self, func: Callable, *args: object) -> None:
        """Обновление интерфейса в конце такта опроса; одинаковые вызовы схлопываются."""
        self._redraw.add(func, *args)

    def toast(self, text: str, tone: str = RED, action: tuple[str, Callable[[], None]] | None = None) -> None:
        """action — (подпись, действие) кнопки тоста: «Вернуть», «Отменить»."""
        self._toast_action = action[1] if action else None
        self.ui.Status.toast_tone = tone
        self.ui.Status.toast_action = action[0] if action else ""
        self.ui.Status.toast = text
        self._alerts.clear_toast()
        self._toast_timer.start(slint.TimerMode.SingleShot, _TOAST, self._on_toast_timeout)

    def offers_back(self, group_id: str, server_id: str) -> bool:
        """С сервера группы ушли, и вернуться на него предлагает сообщение о неотвечающих (DownAlerts)."""
        return self._alerts.offers_back(group_id, server_id)

    def menu(self, items: list[MenuItem], title: str = "", head: MenuHead | None = None, beside: bool = False) -> None:
        """Меню у точки Anchor (кнопка или правый клик, которые его открыли). head — шапка вместо title; beside —
        справа от нажатой IconButton, первый пункт напротив неё."""
        self._menu.show(items, title, head, beside)

    def close_menu(self) -> None:
        self._menu.close()

    def confirm(self, title: str, text: str, on_yes: Callable[[], None], ok: str = "") -> None:
        self.dialogs.confirm(title, text, on_yes, ok)

    def background[R](self, work: Callable[[], R], then: Callable[[R], None]) -> None:
        """work — в пуле окна, then(результат) — в потоке интерфейса на такте опроса."""
        self._pool.submit(lambda: self._calls.put((then, work())))

    def _pick(self, dialog: Callable[[], str], on_pick: Callable[[str], None]) -> None:
        """Системный диалог в пуле pick: окно Slint продолжает отрисовку, второй диалог ждёт закрытия первого. on_pick
        получает путь в потоке интерфейса; отмена — не вызывается."""
        def picked(path: str) -> None:
            if path:
                on_pick(path)
        self._dialogs.submit(lambda: self._calls.put((picked, dialog())))

    def pick_file(self, title: str, filters: list[tuple[str, str]], on_pick: Callable[[str], None],
                  save_as: str = "") -> None:
        """Системный диалог выбора файла (_pick). save_as — диалог сохранения (winapi.pick_file)."""
        self._pick(lambda: winapi.pick_file(title, filters, save_as=save_as), on_pick)

    def pick_exe(self, title: str, on_pick: Callable[[str], None]) -> None:
        """pick_file с фильтром exe; on_pick получает путь."""
        self.pick_file(title, [(T.rule_dialog.exe_files, "*.exe"), (T.settings.all_files, "*.*")], on_pick)

    def pick_folder(self, title: str, on_pick: Callable[[str], None]) -> None:
        """Системный диалог выбора папки — как pick_file."""
        self._pick(lambda: winapi.pick_folder(title), on_pick)

    def _update_core(self) -> None:
        text, tone = core_status(self.ctrl, self._sys_stats)
        self.ui.Status.core_tone = tone
        self.ui.Status.core = " · ".join(text.splitlines())
        down = [f"{group_title(g)}: {state}" for g, state in silent_groups(self.ctrl)]
        tip = "\n".join([T.app.tooltip.format(status=text.splitlines()[0]), *down])
        if self.tray and tip != self._tray_tip:
            self._tray_tip = tip
            self.tray.set_tooltip(tip)

    def retranslate(self) -> None:
        """Язык сменился (common.texts.use): тексты разметки и всё, что собирает Python. Строки лога и
        тосты остаются на языке, на котором появились."""
        ui.retranslate(self.ui)
        self.close_menu()
        self.servers.rebuild()
        self.servers.refresh_groups()
        self.groups.refresh()
        self._rules.refresh()
        self._conns.show()
        self._about.show_update()
        self._show_tun()
        self._update_core()

    def attach_tray(self, tray) -> None:
        self.tray = tray

    def page(self) -> str:
        return self.ui.Status.page

    def on_screen(self, page: str) -> bool:
        """Страница открыта и окно не скрыто в трей. Скрытые страницы не обновляются: смена текста в них — тоже
        перерисовка (docs/gui.md, «Перерисовка»)."""
        return self.visible and self.page() == page

    def _nav(self, key: str) -> None:
        self.ui.Status.page = key
        self._about.play(key == "about")
        self._show_page()

    def _show_page(self) -> None:
        """Открытая страница — по текущему состоянию: скрытой она не обновлялась."""
        key = self.page()
        if key == "subs":
            self.groups.refresh()
        elif key in ("rules", "sites"):
            self._rules.refresh()
        elif key == "conns":
            self._conns.show()
            self._conns.poll()
        elif key == "settings":
            self._settings.check_cores()

    def show_rules(self, group_id: str) -> None:
        """Страница «Правила» с правилами группы."""
        self._rules.show_group(group_id)
        self._nav("rules")

    def show_group(self, group_id: str) -> None:
        """Страница «Серверы»: группа выбрана, списки прокручены к ней и к её рабочему серверу."""
        g = self.ctrl.store.groups.get(group_id)
        if not g:
            return
        self.ctrl.groups.select(g.id)
        self.groups.refresh()
        self.servers.refresh_groups()
        self._nav("subs")
        self.groups.reveal(g.id)
        if srv := self.ctrl.store.catalog.resolve(g):
            self.servers.reveal(srv.id)

    # --- окно и цикл событий ---

    def show(self) -> None:
        self.ui.show()
        self._alerts.hide_notice()   # после show: без видимых окон цикл событий завершился бы
        self.visible = True
        self._about.play(self.page() == "about")
        self.later(self._show_page)
        slint.Timer.single_shot(timedelta(milliseconds=50), self._on_shown)

    def run(self) -> None:
        """Цикл событий. Закрытие последнего видимого окна завершает цикл. Закрыто крестиком главное: с треем и
        «Закрывать в трей» оно остаётся скрытым, а цикл запускается снова; выход — из меню трея. Закрылось уведомление
        (DownAlerts), когда главное уже скрыто, — цикл запускается снова всегда."""
        while True:
            slint.run_event_loop()
            if self._quitting or self.visible and not (self.tray and self.ctrl.store.settings.close_to_tray):
                break
            self.visible = False
            self._about.play(False)

    def _quit(self) -> None:
        self._quitting = True
        if self.tray:
            self.tray.close()
        slint.quit_event_loop()

    # --- обработчики ---

    def _on_shown(self) -> None:
        winapi.style_windows(icon=str(paths.ASSETS / "xrayhub.ico"))
        winapi.on_paint_request(self._guard(self._on_repaint))

    def _on_repaint(self) -> None:
        """Программный отрисовщик выводит только изменённое: окно, которое Windows просит перерисовать, без этого
        осталось бы с тем, что было под ним (docs/gui.md, «Перерисовка»)."""
        self.ui.Status.repaint = not self.ui.Status.repaint

    def _on_toast_timeout(self) -> None:
        self.ui.Status.toast = ""
        self._alerts.clear_toast()
        self._toast_action = None

    def _on_toast_act(self) -> None:
        action = self._toast_action
        self._on_toast_timeout()
        if action:
            action()

    def _on_nav(self, key: str) -> None:
        if key in ("rules", "sites"):
            self._rules.show_group("")
        self._nav(key)

    def _on_restart_core(self) -> None:
        self.ctrl.restart_core()

    def on_copy(self, text: str) -> None:
        self.ui.copy_text(text)
        self.toast(T.app.copied, GREEN)

    def on_set_routing(self, on: bool) -> None:
        """Переключатель «Маршрутизация». Без прав администратора sing-box запросит их через UAC."""
        self.ctrl.set_routing(on)

    def _on_startup(self) -> None:
        if msg := self.ctrl.xray_missing():
            self.toast(msg)
            self._nav("settings")
        self.ctrl.restart_core()   # не sync: проверяется и версия xray из настроек

    # --- события контроллера ---

    def _on_poll(self) -> None:
        for _ in range(500):
            try:
                kind, *args = self.ctrl.events.get_nowait()
            except queue.Empty:
                break
            try:
                self._events[kind](*args)
            except Exception as e:  # noqa: BLE001 — опрос не должен останавливаться
                self._report(e)
        while not self._calls.empty():
            func, arg = self._calls.get_nowait()
            try:
                func(arg)
            except Exception as e:  # noqa: BLE001 — опрос не должен останавливаться
                self._report(e)
        self._alerts.watch_front()
        self._redraw.flush()

    def _on_subs(self) -> None:
        self.later(self.servers.rebuild)

    def _on_sub(self, sub_id: str) -> None:
        self.later(self.servers.rebuild_section, sub_id)

    def _on_groups(self) -> None:
        self.later(self.servers.refresh_groups)
        self.later(self.groups.refresh)
        self.later(self._rules.refresh)
        self.later(self._alerts.refresh)

    def _on_rules(self) -> None:
        self.later(self._rules.refresh)

    def _on_conns(self) -> None:
        self.later(self._conns.show)
        self.later(self._rules.refresh)  # скорость приложений

    def _on_tun(self) -> None:
        self.later(self._show_tun)
        self.later(self._rules.refresh)

    def _show_tun(self) -> None:
        text, tone, hint = tun_status(self.ctrl)
        self.ui.Status.routing = self.ctrl.store.settings.routing_enabled
        self.ui.Status.tun_tone = tone
        self.ui.Status.tun_hint = hint
        self.ui.Status.tun = f"{T.tun.routing}: " + " · ".join(text.splitlines())

    def _on_fastest(self, group_id: str) -> None:
        """Пинг «Выбрать самый быстрый» закончен."""
        self.ctrl.probe.choose_fastest(group_id)

    def _on_down(self, _server_id: str) -> None:
        self._alerts.tell()

    def _on_ping(self, server_id: str) -> None:
        self.later(self.servers.update_ping, server_id)
        self.later(self.groups.refresh)

    def _on_stats(self, stats: dict[str, GroupStats], sys_stats: dict) -> None:
        """stats — Ports.stats этого события: объём за интервал учитывается ровно один раз."""
        self._sys_stats = sys_stats
        self._alerts.tell_held()
        self.groups.add_traffic(stats)
        self.later(self.groups.refresh)
        self.later(self._update_core)

    def _on_core(self) -> None:
        self.later(self._update_core)
        self.later(self.servers.refresh_groups)
        self.later(self.groups.refresh)

    def _on_log(self, line: str) -> None:
        self._log.append(line)

    def _on_error(self, text: str) -> None:
        self.toast(plain(text))
        self._log.append(T.app.log_error + plain(text))

    def _on_info(self, text: str) -> None:
        self.toast(plain(text), GREEN)
        self._log.append(plain(text))

    def _on_busy(self, sub_id: str, busy: bool) -> None:
        self.servers.set_busy(sub_id, busy)

    def _on_update(self, auto: bool) -> None:
        """Состояние обновления (Updates): карточка «О программе»; по расписанию — тост о новой версии;
        MSI скачан — выход и установка (run.pyw); сеть не заблокировать — вопрос, ставить ли без этого."""
        u = self.ctrl.updates
        self._about.show_update()
        if auto and u.state == updates.AVAILABLE and u.release:
            self.toast(T.update.available.format(version=u.release.version), ACCENT,
                       (T.update.details, lambda: self._nav("about")))
        elif u.state == updates.UNGUARDED:
            self.confirm(T.update.unguarded_title, f"{u.error}\n\n{T.update.unguarded_ask}", self._on_install_unguarded,
                         T.update.install)
        elif u.state == updates.READY:
            self.install = u.install_command()
            self._quit()

    def _on_install_unguarded(self) -> None:
        self.ctrl.updates.install_unguarded()

    def _on_tray(self, action: str | tuple) -> None:
        """Пункт меню трея (gui/tray.py). ("route", id правила, "group" | "action", значение) — куда перевести
        приложение; ("down", id группы) — показать группу с неотвечающим сервером."""
        match action:
            case "show":
                self.bring_up()
            case "exit":
                self._quit()
            case ("down", group_id):
                self._alerts.open(group_id)
            case ("route", rule_id, "group", group_id):
                self.ctrl.rules.route_to_group(rule_id, group_id)
                warn_group_off(self, rule_id)
            case ("route", rule_id, _, target):
                self.ctrl.rules.route_direct(rule_id, target)

    def bring_up(self) -> None:
        """Показать окно впереди других программ."""
        self.show()
        slint.Timer.single_shot(timedelta(milliseconds=50), self._on_front)

    def _on_front(self) -> None:
        winapi.style_windows(front=True)
