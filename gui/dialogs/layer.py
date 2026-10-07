"""Слой диалогов: открыт один диалог (`Dialogs.open`), кнопка «OK» и Esc идут в его обработчики; поверх —
панель серверов, выбор запущенного приложения и подтверждение. Здесь же короткие диалоги: подписка,
переименование группы; правило, «Через», объединение автогрупп и «Сведения» — в своих модулях."""
from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING

from app.state.models import DEFAULT_UA, Group, Rule, Subscription
from common import winapi
from common.parser.models import Server
from common.parser.parse import subscription_url
from gui.kit.texts import T
from .info import InfoDialog
from .merge import MergeDialog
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
        self._target = TargetDialog(win, self, self._panel)
        self._merge = MergeDialog(win, self)
        self._details = InfoDialog(win, self)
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

    def subscription(self, on_save: Callable[[Subscription], None], sub: Subscription | None = None) -> None:
        """on_save получает новую подписку или копию sub с тем же id."""
        g = self._g
        g.url, g.sub_name = (sub.url, sub.name) if sub else ("", "")
        g.ua, g.hwid = (sub.user_agent, sub.hwid) if sub else (DEFAULT_UA, "")
        self.open("sub", T.sub_dialog.title_edit if sub else T.sub_dialog.title_new,
                  T.dialog.save if sub else T.dialog.add, lambda: self._on_sub_ok(sub, on_save))

    def _on_sub_ok(self, sub: Subscription | None, on_save: Callable[[Subscription], None]) -> None:
        g = self._g
        raw = g.url.strip()
        url = subscription_url(raw) or (raw if raw.startswith(("http://", "https://")) else "")
        if not url:
            self.error(T.sub_dialog.url_error)
            return
        name, ua, hwid = g.sub_name.strip(), g.ua.strip() or DEFAULT_UA, g.hwid.strip()
        if sub:
            sub = replace(sub, name=name or sub.name, url=url, user_agent=ua, hwid=hwid)
        else:
            sub = Subscription(name, url, ua, hwid)
        self.close()
        on_save(sub)

    def _on_generate_hwid(self) -> None:
        self._g.hwid = uuid.uuid4().hex[:16]

    # --- группа ---

    def rename(self, group: Group, on_save: Callable[[str, str], str]) -> None:
        """on_save(id, имя) → '' или ошибка (под полем)."""
        self._g.group_name = group.name
        self.open("rename", T.rename_dialog.title, T.dialog.save, lambda: self._on_rename_ok(group, on_save))

    def _on_rename_ok(self, group: Group, on_save: Callable[[str, str], str]) -> None:
        if err := on_save(group.id, self._g.group_name):
            self.error(err)
        else:
            self.close()

    def pin_server(self, group: Group, on_pick: Callable[[Server], None]) -> None:
        """Панель «Закрепить сервер» рядом с меню: закреплённые серверы группы неактивны, свободный подписан."""
        found = self._win.ctrl.store.catalog.locate(group)
        marks = {(srv.source, srv.id): {"hint": T.target.free} if r is group.free
                 else {"hint": T.target.pinned, "disabled": True}
                 for r in group.refs if (srv := found.get(r.server_id))}
        self._panel.open(marks, on_pick)

    def auto_server(self, group: Group | None, on_pick: Callable[[Server], None], merge: bool) -> None:
        """Выбор сервера автогруппы: серверы по подпискам, текущий отмечен, поиск — плоский список. Сервер другой
        автогруппы подписан её портом и приложениями; merge — при наведении на него плашка о слиянии."""
        self._panel.open({}, on_pick, group, merge)

    def free_server(self, group: Group, on_pick: Callable[[Server], None]) -> None:
        """Выбор свободного сервера группы под кнопкой карточки, как у автогруппы; закреплённые неактивны."""
        found = self._win.ctrl.store.catalog.locate(group)
        marks = {(srv.source, srv.id): {"hint": T.target.pinned, "disabled": True}
                 for r in group.pinned if (srv := found.get(r.server_id))}
        self._panel.open(marks, on_pick, group)

    def merge(self, target: Group, source: Group, on_merge: Callable[[Group, Group], None]) -> None:
        """«Объединить автогруппы»: по умолчанию остаётся target; on_merge(оставшаяся, удаляемая)."""
        self._merge.open(target, source, on_merge)

    def info(self, title: str, items: list[tuple[str, str]]) -> None:
        """«Сведения»: (подпись, значение), пустые не показываются; обновляет info_update."""
        self._details.open(title, items)

    def info_update(self, items: list[tuple[str, str]], error: str = "") -> None:
        """Новые значения, если «Сведения» открыты; error — строка под значениями."""
        if self.showing() == "info":
            self._details.update(items, error)

    # --- правило ---

    def rule(self, on_save: Callable[[Rule], None], rule: Rule | None = None, new: bool = False) -> None:
        """on_save получает новое правило или копию rule с тем же id; new — rule не из списка, а заполненные поля
        нового правила."""
        self._rule.open(on_save, rule, new)

    def target(self, rule: Rule, on_group: Callable[[str, str], None], on_server: Callable[[str, Server], None],
               on_action: Callable[[str, str], None]) -> None:
        """Цель правила: группа (on_group(id правила, id группы)), отдельный сервер — его автогруппа
        (on_server(id правила, сервер)), DIRECT или BLOCK (on_action(id правила, действие))."""
        self._target.open(rule, on_group, on_server, on_action)

    def pick_app(self, on_pick: Callable[[str], None]) -> None:
        """Список запущенных приложений; on_pick получает имя exe."""
        self._picker.open(on_pick)

    # --- подтверждение ---

    def confirm(self, title: str, text: str, on_yes: Callable[[], None]) -> None:
        g = self._g
        self._yes = on_yes
        g.confirm_title, g.confirm_ok = title, T.dialog.delete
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
