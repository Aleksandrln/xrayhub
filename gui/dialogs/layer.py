"""Слой диалогов: открыт один диалог (`Dialogs.open`), кнопка «OK» и Esc идут в его обработчики; поверх —
панель серверов, окно цели правила, выбор запущенного приложения и подтверждение. Здесь же диалог подписки; правило,
«Сведения» и архив настроек — в своих модулях."""
from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING

from app.state.catalog import MANUAL
from app.state.models import DEFAULT_UA, Group, Rule, Subscription, device_hwid
from common import winapi
from common.parser.models import Server
from common.parser.parse import parse_text, subscription_url
from common.texts import T
from .backup import BackupDialog
from .info import InfoDialog
from .picker import AppPicker
from .rule import RuleDialog
from .servers import ServerPanel
from .target import TargetDialog

if TYPE_CHECKING:
    from gui.window import MainWindow


class Dialogs:
    def __init__(self, win: MainWindow) -> None:
        self._win = win
        self._g = win.ui.Dialogs
        self._g.can_browse = winapi.IS_WINDOWS
        self._ok: Callable[[], None] = self.close      # «OK» открытого диалога
        self._yes: Callable[[], None] | None = None    # подтверждение
        self._panel = ServerPanel(win)
        self._picker = AppPicker(win)
        self._rule = RuleDialog(win, self, self._picker)
        self._target = TargetDialog(win, self._panel)
        self._details = InfoDialog(win, self)
        self._backup = BackupDialog(win, self)
        win.bind(self._g, ok=self._on_ok, cancel=self._on_cancel, generate_hwid=self._on_generate_hwid,
                 confirmed=self._on_confirmed)

    def open(self, kind: str, title: str, ok_text: str, on_ok: Callable[[], None]) -> None:
        g = self._g
        g.title, g.ok_text, g.error = title, ok_text, ""
        self._ok = on_ok
        g.open = kind

    def showing(self) -> str:
        """Вид открытого диалога; "" — закрыт."""
        return self._g.open

    def close(self) -> None:
        self._g.open = ""
        self._panel.close()

    def error(self, text: str) -> None:
        """Ошибка под полями открытого диалога."""
        self._g.error = text

    # --- подписка ---

    def subscription(self, on_save: Callable[[Subscription], None], sub: Subscription | None = None,
                     on_servers: Callable[[list[Server]], None] | None = None) -> None:
        """on_save получает новую подписку или копию sub с тем же id; on_servers — серверы, если вместо подписки
        введена ссылка на сервер (vless://…); None — такая ссылка не принимается."""
        g = self._g
        g.url, g.sub_name = (sub.url, sub.name) if sub else ("", "")
        g.ua, g.hwid = (sub.user_agent, sub.hwid) if sub else (DEFAULT_UA, device_hwid())
        self.open("sub", T.sub_dialog.title_edit if sub else T.sub_dialog.title_new,
                  T.dialog.save if sub else T.dialog.add, lambda: self._on_sub_ok(sub, on_save, on_servers))

    def _on_server_link(self, link: str, on_servers: Callable[[list[Server]], None]) -> None:
        servers, errors = parse_text(link)
        if not servers:
            self.error(errors[0] if errors else T.sub_dialog.link_error)
            return
        have = {s.raw: s.name for s in self._win.ctrl.store.catalog.servers_in(MANUAL)}
        if twin := next((have[s.raw] for s in servers if s.raw in have), None):
            self.error(T.sub_dialog.server_taken.format(name=twin))
            return
        if (name := self._g.sub_name.strip()) and len(servers) == 1:
            servers[0].name = name
        self.close()
        on_servers(servers)

    def _on_sub_ok(self, sub: Subscription | None, on_save: Callable[[Subscription], None],
                   on_servers: Callable[[list[Server]], None] | None) -> None:
        g = self._g
        raw = g.url.strip()
        url = subscription_url(raw) or (raw if raw.startswith(("http://", "https://")) else "")
        if not url and on_servers and raw.partition("://")[0].isalnum() and "://" in raw:
            self._on_server_link(raw, on_servers)
            return
        if not url:
            self.error(T.sub_dialog.link_error if on_servers else T.sub_dialog.url_error)
            return
        if (twin := self._win.ctrl.store.catalog.with_url(url)) and not (sub and twin.id == sub.id):
            self.error(T.sub_dialog.url_taken.format(name=twin.name))
            return
        name, ua, hwid = g.sub_name.strip(), g.ua.strip() or DEFAULT_UA, g.hwid.strip()
        if not all(v.isascii() and v.isprintable() for v in (ua, hwid)):
            self.error(T.sub_dialog.header_error)
            return
        if sub:
            sub = replace(sub, name=name or sub.name, url=url, user_agent=ua, hwid=hwid)
        else:
            sub = Subscription(name, url, ua, hwid)
        self.close()
        on_save(sub)

    def _on_generate_hwid(self) -> None:
        self._g.hwid = uuid.uuid4().hex[:16]

    # --- группа ---

    def pin_server(self, group: Group, on_pick: Callable[[Server], None]) -> None:
        """Панель «Выбрать VPN» рядом с меню: закреплённые серверы группы неактивны, свободный подписан."""
        found = self._win.ctrl.store.catalog.found(group)
        marks = {(srv.source, srv.id): {"hint": T.target.free} if r is group.free
                 else {"hint": T.target.pinned, "disabled": True}
                 for r in group.refs if (srv := found.get(r.server_id))}
        self._panel.open(marks, on_pick)

    def server(self, on_pick: Callable[[Server], None]) -> None:
        """Выбор сервера: серверы по подпискам, поиск — плоский список."""
        self._panel.open({}, on_pick)

    def free_server(self, group: Group, on_pick: Callable[[Server], None]) -> None:
        """Выбор свободного сервера группы под кнопкой карточки: текущий отмечен и первый в своей подписке,
        остальные подписки свёрнуты; закреплённые неактивны."""
        found = self._win.ctrl.store.catalog.found(group)
        marks = {(srv.source, srv.id): {"hint": T.target.pinned, "disabled": True}
                 for r in group.pinned if (srv := found.get(r.server_id))}
        self._panel.open(marks, on_pick, group)

    def info(self, title: str, items: list[tuple[str, str]]) -> None:
        """«Сведения»: (подпись, значение), пустые не показываются; обновляет info_update."""
        self._details.open(title, items)

    def info_update(self, items: list[tuple[str, str]], error: str = "") -> None:
        """Новые значения, если «Сведения» открыты; error — строка под значениями."""
        if self.showing() == "info":
            self._details.update(items, error)

    def backup(self, load: bool, on_loaded: Callable[[], None]) -> None:
        """Сохранить настройки в архив или (load) загрузить из него; on_loaded — после загрузки."""
        self._backup.open(load, on_loaded)

    # --- правило ---

    def rule(self, on_save: Callable[[Rule], None], rule: Rule | None = None, new: bool = False,
             site: bool = False) -> None:
        """on_save получает новое правило или копию rule с тем же id; new — rule не из списка, а заполненные поля
        нового правила; site — новое правило адресов и сетей, иначе приложений (у rule с условиями — по ним)."""
        self._rule.open(on_save, rule, new, site)

    def target(self, title: str, current: tuple[str, str], on_group: Callable[[str], None],
               on_server: Callable[[Server], None], on_action: Callable[[str], None]) -> None:
        """Окно цели правила поверх страницы или диалога: current — (действие, id группы), см. rows.rule_choice;
        on_server — сервер из «Новая группа…»."""
        self._target.open(title, current, on_group, on_server, on_action)

    # --- подтверждение ---

    def confirm(self, title: str, text: str, on_yes: Callable[[], None], ok: str = "") -> None:
        """ok — подпись кнопки согласия, пусто — «Удалить»."""
        g = self._g
        self._yes = on_yes
        g.confirm_title, g.confirm_ok = title, ok or T.dialog.delete
        g.confirm = text

    def _on_confirmed(self) -> None:
        self._g.confirm = ""
        if self._yes:
            self._yes()

    # --- кнопки диалога ---

    def _on_ok(self) -> None:
        self._ok()

    def _on_cancel(self) -> None:
        self.close()
