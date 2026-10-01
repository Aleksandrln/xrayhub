"""Владельцы диалогов (макет gui/layout/dialogs.py). new_draft строит черновик из элемента, с которого диалог
открыт; on_ok проверяет черновик: ошибка — возвращённый текст, иначе manager.done(результат) отдаёт его
подписчику группы."""
from __future__ import annotations

import tkinter as tk
import uuid
from dataclasses import dataclass, field, replace
from types import SimpleNamespace

from app.controller import Controller
from app.models import DEFAULT_UA, Subscription
from common.parser.parse import subscription_url
from gui.kit.texts import T
from gui.present import source_title


@dataclass
class _SubDraft:
    url: str = ""
    name: str = ""
    user_agent: str = DEFAULT_UA
    hwid: str = ""


@dataclass
class _LinksDraft:
    text: str = ""


@dataclass
class _GroupDraft:
    name: str = ""
    subs: set[str] = field(default_factory=set)  # sub_id подписок, входящих в группу целиком


@dataclass
class _PortDraft:
    port: str = ""


class SubscriptionDialog:
    """Новая подписка (SubForm.new) или изменение подписки группы (SubForm.edit); результат — Subscription."""

    def __init__(self, ctrl: Controller) -> None:
        self._ctrl = ctrl
        self._sub: Subscription | None = None

    def new_draft(self, group: SimpleNamespace | None) -> _SubDraft:
        self._sub = sub = group and self._ctrl.store.subscription(group.id)
        return _SubDraft(sub.url, sub.name, sub.user_agent, sub.hwid) if sub else _SubDraft()

    def on_generate_hwid(self) -> None:
        self.ui.hwid = uuid.uuid4().hex[:16]

    def on_ok(self) -> str | None:
        d = self.ui
        raw = d.url.strip()
        url = subscription_url(raw) or (raw if raw.startswith(("http://", "https://")) else "")
        if not url:
            return T.sub_dialog.url_error
        name, ua, hwid = d.name.strip(), d.user_agent.strip() or DEFAULT_UA, d.hwid.strip()
        if self._sub:
            sub = replace(self._sub, name=name or self._sub.name, url=url, user_agent=ua, hwid=hwid)
        else:
            sub = Subscription(name, url, ua, hwid)
        self.manager.done(sub)
        return None


class LinksDialog:
    """Начальный текст — ссылки из буфера обмена; результат — текст."""

    def new_draft(self, _item: object) -> _LinksDraft:
        try:
            clip = self.manager.root.clipboard_get()
        except tk.TclError:
            clip = ""
        return _LinksDraft(clip if "://" in clip or clip.strip().startswith(("{", "[")) else "")

    def on_ok(self) -> None:
        self.manager.done(self.ui.text)


class PortDialog:
    """Порт привязки; результат — номер порта."""

    def new_draft(self, binding: SimpleNamespace) -> _PortDraft:
        return _PortDraft(str(binding.port))

    def on_ok(self) -> str | None:
        try:
            port = int(self.ui.port)
        except ValueError:
            return T.port_dialog.error
        self.manager.done(port)
        return None


class GroupDialog:
    """Имя группы и подписки, входящие в неё целиком; результат — (имя, sub_id подписок)."""

    def __init__(self, ctrl: Controller) -> None:
        self._ctrl = ctrl

    def new_draft(self, group: SimpleNamespace) -> _GroupDraft:
        g = self._ctrl.store.group(group.id)
        return _GroupDraft(g.name, {m.sub_id for m in g.members if not m.server_id}) if g else _GroupDraft()

    def get_subs(self) -> SimpleNamespace:
        return SimpleNamespace(subs=[
            SimpleNamespace(id=sid, title=source_title(self._ctrl, sid), on=sid in self.ui.subs)
            for sid in self._ctrl.store.sources()])

    def on_sub_toggle(self, sub: SimpleNamespace, on: bool) -> None:
        (self.ui.subs.add if on else self.ui.subs.discard)(sub.id)

    def on_ok(self) -> None:
        subs = [sid for sid in self._ctrl.store.sources() if sid in self.ui.subs]
        self.manager.done((self.ui.name.strip(), subs))
