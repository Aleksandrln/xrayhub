"""Панель «Группы»: плашка «включить/выключить все», вкладки «Группы» (карточки: порт, закреплённые серверы
и свободный, трафик) и «Автогруппы» (строки: сервер, приложения, порт)."""
from __future__ import annotations

import time
from datetime import timedelta
from typing import TYPE_CHECKING

import slint

from app.models import Group, Ref
from common.parser.models import Server
from gui.kit.flags import flag
from gui.kit.texts import T
from gui.kit.theme import (ACCENT, GREEN, GREY, MUTED, RED, YELLOW, fmt_clock, fmt_speed, fmt_traffic, ping_text,
                           plain, split_flag)
from gui.kit.ui import Rows
from gui.present import group_status, group_title, rule_title, source_title

if TYPE_CHECKING:
    from gui.window import MainWindow


class GroupsPanel:
    def __init__(self, win: "MainWindow") -> None:
        self._win = win
        self._cards = Rows()
        self._autos = Rows()
        self._tab = "groups"
        self._since: dict[str, float] = {}  # id группы → time.monotonic() перехода в «работает»
        self._port_edit: dict | None = None  # правка порта: id группы, черновик, ошибка
        g = win.ui.Groups
        g.cards, g.autos, g.tab = self._cards, self._autos, self._tab
        win.bind(g, power=self._on_power, add=self._on_add, select=self._on_select, menu=self._on_menu,
                 switch=self._on_switch, copy=self._on_copy, edit_port=self._on_edit_port,
                 save_port=self._on_save_port, cancel_port=self._on_cancel_port, port_typed=self._on_port_typed,
                 show_tab=self._on_show_tab, slot_pick=self._on_slot_pick, slot_pin=self._on_slot_pin,
                 slot_menu=self._on_slot_menu)
        self._timer = slint.Timer()
        self._timer.start(slint.TimerMode.Repeated, timedelta(seconds=1), self._on_tick)

    def rebuild(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        """Карточки и строки автогрупп по store: интерфейс получает только изменённые."""
        self._track()
        store, ui = self._win.ctrl.store, self._win.ui.Groups
        if self._port_edit and not store.group(self._port_edit["id"]):
            self._port_edit = None
        manual, auto = store.manual_groups(), store.auto_groups()
        ui.empty = not manual
        ui.n_groups, ui.n_auto = len(manual), len(auto)
        ui.count = T.groups.count.format(n=len(manual), on=sum(g.enabled for g in manual))
        ui.auto_count = T.groups.auto_count.format(n=len(auto), on=sum(g.enabled for g in auto))
        ui.port_editing = self._port_edit is not None
        self._cards.show([self._card(g) for g in manual])
        self._autos.show([self._auto(g) for g in auto])
        self._show_power()

    def _common(self, g: Group) -> dict:
        """Поля карточки и строки автогруппы: питание, состояние, правка порта."""
        status, tone = group_status(self._win.ctrl, g)
        edit = self._port_edit if self._port_edit and self._port_edit["id"] == g.id else None
        return {
            "id": g.id, "name": group_title(g), "live": tone == GREEN, "enabled": g.enabled,
            "power_tone": GREY if not g.enabled else tone if tone in (RED, YELLOW) else ACCENT,
            "port": str(g.port) if g.port else "", "editing": bool(edit),
            "draft": edit["draft"] if edit else "", "port_error": edit["error"] if edit else "",
        }, status, tone

    def _card(self, g: Group) -> dict:
        ctrl, store = self._win.ctrl, self._win.ctrl.store
        common, status, tone = self._common(g)
        found = store.locate(g)
        stats = ctrl.ports.stats.get(g.port) if common["live"] else None
        return common | {
            "dim": not g.port, "selected": store.selected_group() is g, "status": status, "status_tone": tone,
            "timer": fmt_clock(time.monotonic() - self._since[g.id] if g.id in self._since else 0),
            "timer_tone": ACCENT if common["live"] else GREY,
            "listen": f"{store.settings.listen}:", "has_port": bool(g.port),
            "traffic": fmt_traffic(stats["up"], stats["down"]) if stats else "",
            "pinned_title": T.groups.pinned.format(n=len(g.pinned)),
            "pinned": [self._slot(g, r, found) for r in g.pinned],
            "has_free": g.free is not None,
            "free": self._slot(g, g.free, found) if g.free else self._slot(g, Ref("", ""), {}),
        }

    def _slot(self, g: Group, ref: Ref, found: dict[str, Server]) -> dict:
        ctrl = self._win.ctrl
        srv = found.get(ref.server_id)
        cc, name = split_flag(srv.name if srv else ref.name)
        ping, ping_tone = ping_text(ctrl.pings.ms.get(srv.id, False) if srv else False)
        return {"key": ref.server_id, "name": name or ref.name, "missing": srv is None and bool(ref.server_id),
                "detail": source_title(ctrl, ref.sub_id) if srv else T.groups.missing, "flag": flag(cc),
                "ping": ping, "ping_tone": ping_tone, "working": bool(g.working) and g.working == ref.server_id}

    def _auto(self, g: Group) -> dict:
        ctrl, store = self._win.ctrl, self._win.ctrl.store
        common, status, tone = self._common(g)
        srv = store.resolve(g)
        cc, name = split_flag(srv.name if srv else g.pinned[0].name if g.pinned else g.name)
        ping, ping_tone = ping_text(ctrl.pings.ms.get(srv.id, False) if srv else False)
        apps = ", ".join(rule_title(r) for r in store.rules_of(g))
        detail, detail_tone = (apps, GREY) if tone in (GREEN, GREY) else (status, tone)
        return common | {"name": name or g.name, "flag": flag(cc), "detail": detail, "detail_tone": detail_tone,
                         "ping": ping, "ping_tone": ping_tone}

    def _track(self) -> None:
        ctrl, now = self._win.ctrl, time.monotonic()
        running = {g.id for g in ctrl.store.groups if group_status(ctrl, g)[1] == GREEN}
        self._since = {gid: self._since.get(gid, now) for gid in running}

    def _show_power(self) -> None:
        """Плашка: состояние, время работы, сколько включённых групп (обычных и авто) работает, их трафик."""
        ctrl, groups, ui = self._win.ctrl, self._win.ctrl.store.groups, self._win.ui.Groups
        enabled = [g for g in groups if g.enabled]
        running = T.groups.running.format(n=len(self._since), total=len(enabled))
        if self._since:
            tone, caption = ACCENT, T.power.on
            clock = fmt_clock(time.monotonic() - min(self._since.values()))
        else:
            tones = {group_status(ctrl, g)[1] for g in enabled}
            tone, caption = (GREY, T.power.off) if not tones else (RED, T.power.error) if tones == {RED} \
                else (YELLOW, T.power.wait)
            clock = fmt_clock(0)
        ui.power_tone, ui.power_on, ui.state = tone, bool(self._since), caption
        ui.timer, ui.timer_tone = f"{clock} · {running}", tone if tone != GREY else MUTED
        stats = [s for g in groups if g.id in self._since and (s := ctrl.ports.stats.get(g.port))]
        up, down = sum(s["up"] for s in stats), sum(s["down"] for s in stats)
        ui.up = T.groups.up.format(speed=fmt_speed(up)) if stats else ""
        ui.down = T.groups.down.format(speed=fmt_speed(down)) if stats else ""

    def _group_menu(self, g: Group) -> None:
        socks, http = f"socks5://127.0.0.1:{g.port}", f"http://127.0.0.1:{g.port}"
        on = g.enabled
        self._win.menu([
            (T.groups.menu_edit, lambda: self._on_edit(g)),
            (T.groups.menu_disable if on else T.groups.menu_enable, lambda: self._on_set_enabled(g, not on)),
            (T.groups.menu_add_server, self._server_items(g)),
            (T.groups.ping_all, lambda: self._on_ping_all(g)),
            g.port and (T.groups.menu_copy.format(url=socks), lambda: self._win.on_copy(socks)),
            g.port and (T.groups.menu_copy.format(url=http), lambda: self._win.on_copy(http)),
            "-",
            (T.groups.menu_delete, lambda: self._on_delete(g)),
        ], group_title(g))

    def _auto_menu(self, g: Group) -> None:
        store = self._win.ctrl.store
        socks = f"socks5://127.0.0.1:{g.port}"
        self._win.menu([
            (T.groups.menu_port, lambda: self._on_edit_port(g.id)),
            (T.groups.menu_make, lambda: self._on_make_group(g)),
            (T.groups.menu_move_apps, [(group_title(x), lambda x=x: self._on_move_apps(g, x))
                                       for x in store.manual_groups()]),
            (T.section.check_ping, lambda: self._on_ping_all(g)),
            "-",
            g.port and (T.groups.menu_copy.format(url=socks), lambda: self._win.on_copy(socks)),
            (T.groups.auto_note,),
        ], T.groups.auto_title.format(name=group_title(g), port=g.port))

    def _server_items(self, g: Group) -> list:
        """Серверы, которых нет среди закреплённых, по подпискам."""
        store = self._win.ctrl.store
        have = {r.server_id for r in g.pinned}
        store.locate(g)
        return [(source_title(self._win.ctrl, sid), [(plain(s.name), lambda s=s: self._on_add_server(g, s))
                                                     for s in store.servers.get(sid, []) if s.id not in have])
                for sid in store.sources()]

    def _group(self, group_id: str) -> Group | None:
        return self._win.ctrl.store.group(group_id)

    def _ref(self, g: Group, server_id: str) -> Ref | None:
        return next((r for r in g.refs if r.server_id == server_id), None)

    # --- обработчики ---

    def _on_tick(self) -> None:
        """Таймеры плашки и карточек; состояния групп обновляют события контроллера."""
        self.refresh()

    def _on_power(self) -> None:
        ctrl = self._win.ctrl
        ctrl.set_all(not any(g.enabled for g in ctrl.store.groups))

    def _on_add(self) -> None:
        self._win.ctrl.add_group(T.groups.default_name)

    def _on_show_tab(self, key: str) -> None:
        self._tab = self._win.ui.Groups.tab = key

    def _on_select(self, group_id: str) -> None:
        self._win.ctrl.select_group(group_id)
        self._win.servers.refresh_groups()
        self.refresh()

    def _on_menu(self, group_id: str) -> None:
        if g := self._group(group_id):
            (self._auto_menu if g.auto else self._group_menu)(g)

    def _on_switch(self, group_id: str, on: bool) -> None:
        self._win.ctrl.set_group_enabled(group_id, on)
        self.refresh()  # группу без сервера не включить: кнопка остаётся выключенной

    def _on_copy(self, group_id: str) -> None:
        if g := self._group(group_id):
            self._win.on_copy(f"socks5://127.0.0.1:{g.port}")

    def _on_edit_port(self, group_id: str) -> None:
        """Правка порта в карточке или строке автогруппы; у группы без порта черновик — свободный порт."""
        if g := self._group(group_id):
            self._port_edit = {"id": g.id, "draft": str(g.port or self._win.ctrl.free_port()), "error": ""}
            self.refresh()

    def _on_save_port(self, group_id: str, text: str) -> None:
        """Новый порт автогруппы делает её обычной группой: тост с отменой."""
        text = text.strip()
        g = self._group(group_id)
        was_auto, old = bool(g and g.auto), g.port if g else 0
        err = self._win.ctrl.set_port(group_id, int(text)) if text.isdigit() else T.groups.port_digits
        if err:
            self._port_edit = {"id": group_id, "draft": text, "error": err}
        else:
            self._port_edit = None
            if was_auto:
                self._promoted(g, old)
            else:
                self._win.toast(T.groups.port_saved, GREEN)
        self.refresh()

    def _promoted(self, g: Group, old_port: int) -> None:
        self._win.toast(T.groups.promoted.format(name=group_title(g), port=g.port), GREEN,
                        (T.groups.undo, lambda: self._on_demote(g.id, old_port)))

    def _on_demote(self, group_id: str, port: int) -> None:
        self._win.ctrl.demote(group_id, port)

    def _on_cancel_port(self) -> None:
        self._port_edit = None
        self.refresh()

    def _on_port_typed(self, group_id: str) -> None:
        """Ввод после ошибки: рамка и текст ошибки снимаются."""
        if self._port_edit and self._port_edit["id"] == group_id:
            self._port_edit["error"] = ""
            self.refresh()

    def _on_slot_pick(self, group_id: str, server_id: str) -> None:
        if server_id:
            self._win.ctrl.pick(group_id, server_id)

    def _on_slot_pin(self, group_id: str, server_id: str) -> None:
        """Булавка свободного закрепляет его, булавка закреплённого — открепляет."""
        g = self._group(group_id)
        if not g or not (ref := self._ref(g, server_id)):
            return
        if ref is g.free:
            self._win.ctrl.pin(group_id)
        else:
            self._win.ctrl.unpin(group_id, server_id)

    def _on_slot_menu(self, group_id: str, server_id: str) -> None:
        g = self._group(group_id)
        if not g or not (ref := self._ref(g, server_id)):
            return
        srv = self._win.ctrl.store.find(ref)
        free = ref is g.free
        self._win.menu([
            g.working != server_id and (T.groups.menu_use, lambda: self._on_slot_pick(group_id, server_id)),
            (T.hint.pin if free else T.hint.unpin, lambda: self._on_slot_pin(group_id, server_id)),
            srv and (T.section.check_ping, lambda: self._on_ping(srv)),
            "-",
            (T.groups.menu_remove, lambda: self._on_remove(group_id, server_id)),
        ], plain(split_flag(ref.name)[1] or ref.name))

    def _on_ping(self, server: Server) -> None:
        self._win.ctrl.ping([server])

    def _on_remove(self, group_id: str, server_id: str) -> None:
        self._win.ctrl.remove_from_group(group_id, server_id)

    def _on_ping_all(self, g: Group) -> None:
        self._win.ctrl.ping_group(g)

    def _on_add_server(self, g: Group, server: Server) -> None:
        self._win.ctrl.add_pinned(g.id, server)

    def _on_make_group(self, g: Group) -> None:
        old = g.port
        self._win.ctrl.make_group(g.id)
        self._promoted(g, old)

    def _on_move_apps(self, g: Group, to: Group) -> None:
        self._win.ctrl.move_apps(g.id, to.id)

    def _on_edit(self, g: Group) -> None:
        self._win.dialogs.group(g, self._on_save_edited)

    def _on_save_edited(self, group_id: str, name: str, port: int) -> str:
        return self._win.ctrl.update_group(group_id, name, port)

    def _on_set_enabled(self, g: Group, on: bool) -> None:
        self._win.ctrl.set_group_enabled(g.id, on)

    def _on_delete(self, g: Group) -> None:
        apps = len(self._win.ctrl.store.rules_of(g))
        text = T.groups.delete_ask_apps.format(name=group_title(g), n=apps) if apps else \
            T.groups.delete_ask.format(name=group_title(g))
        self._win.confirm(T.groups.delete_title, text, lambda: self._on_delete_confirmed(g))

    def _on_delete_confirmed(self, g: Group) -> None:
        self._win.ctrl.remove_group(g.id)
