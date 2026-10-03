"""Панель «Группы»: плашка «включить/выключить все», вкладки «Группы» (карточки: порт, закреплённые серверы
и свободный, трафик) и «Автогруппы» (строки: выбор сервера, состояние и адрес, приложения; раскрытая — приложения
с трафиком и их меню). Приложения переносятся между автогруппами перетаскиванием чипа, из меню приложения или
в режиме выбора; автогруппа целиком — «Объединить с ▸». Каждый перенос — тост с «Вернуть»."""
from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import timedelta
from pathlib import PureWindowsPath
from typing import TYPE_CHECKING

import slint

from app.controller import AutoChange
from app.models import Group, Ref, Rule
from common import winapi
from common.parser.models import Server
from gui.kit.flags import flag
from gui.kit.menu import Item, Label, MenuHead, MenuItem
from gui.kit.texts import T
from gui.kit.theme import (ACCENT, GREEN, GREY, MUTED, RED, YELLOW, app_hue, fmt_clock, fmt_speed, fmt_traffic,
                           ping_text, plain, plural, split_flag)
from gui.kit.ui import Rows
from gui.present import (ago, apps_text, group_status, group_title, rule_speeds, rule_target, rule_title,
                         source_title)

if TYPE_CHECKING:
    from gui.window import MainWindow

_LOOPBACK = "127.0.0.1"  # адрес порта в меню и при копировании: с этой машины, даже когда порт слушает 0.0.0.0
_SEARCH_FROM = 7  # автогрупп в меню приложения, с которых над ними поле поиска


def _address(g: Group) -> str:
    return f"{_LOOPBACK}:{g.port}" if g.port else T.groups.no_port


@dataclass
class _PortEdit:
    """Правка порта в карточке или строке автогруппы."""
    group_id: str
    draft: str
    error: str = ""


class GroupsPanel:
    def __init__(self, win: "MainWindow") -> None:
        self._win = win
        self._cards = Rows()
        self._autos = Rows()
        self._since: dict[str, float] = {}  # id группы → time.monotonic() перехода в «работает»
        self._port_edit: _PortEdit | None = None
        self._open = ""  # id раскрытой автогруппы
        self._picked: set[str] | None = None  # режим выбора: id отмеченных правил; None — режим выключен
        g = win.ui.Groups
        g.cards, g.autos, g.tab = self._cards, self._autos, "groups"
        win.bind(g, power=self._on_power, add=self._on_add, select=self._on_select, menu=self._on_menu,
                 switch=self._on_switch, copy=self._on_copy, edit_port=self._on_edit_port,
                 save_port=self._on_save_port, cancel_port=self._on_cancel_port, port_typed=self._on_port_typed,
                 show_tab=self._on_show_tab, slot_pick=self._on_slot_pick, slot_pin=self._on_slot_pin,
                 slot_menu=self._on_slot_menu, change_server=self._on_change_server, toggle=self._on_toggle,
                 app_menu=self._on_app_menu, add_app=self._on_add_app, open_rules=self._on_open_rules,
                 drop=self._on_drop, drop_new=self._on_drop_new, pick_app=self._on_pick_app, select_cancel=self._on_select_cancel,
                 select_move=self._on_select_move)
        self._timer = slint.Timer()
        self._timer.start(slint.TimerMode.Repeated, timedelta(seconds=1), self._on_tick)

    def refresh(self) -> None:
        """Карточки и строки автогрупп по store: интерфейс получает только изменённые."""
        self._track()
        store, ui = self._win.ctrl.store, self._win.ui.Groups
        if self._port_edit and not store.group(self._port_edit.group_id):
            self._port_edit = None
        manual, auto = store.manual_groups(), store.auto_groups()
        if self._picked is not None:
            self._picked &= {r.id for g in auto for r in store.rules_of(g)}
            if not auto:
                self._picked = None
        ui.empty = not manual
        ui.n_groups, ui.n_auto = len(manual), len(auto)
        ui.count = T.groups.count.format(n=len(manual), on=sum(g.enabled for g in manual))
        ui.auto_count = T.groups.auto_count.format(n=len(auto), on=sum(g.enabled for g in auto))
        ui.port_editing = self._port_edit is not None
        ui.selecting = self._picked is not None
        ui.picked = len(self._picked or ())
        ui.picked_text = T.groups.picked.format(n=ui.picked)
        self._cards.show([self._card(g) for g in manual])
        # Пока тянут приложение, строки автогрупп не обновляются: новая модель чипов пересоздала бы чип под
        # курсором вместе с его нажатием.
        if not ui.drag_app:
            speeds = rule_speeds(self._win.ctrl)
            self._autos.show([self._auto(g, speeds) for g in auto])
        self._show_power()

    def _row_status(self, g: Group) -> tuple[str, str]:
        """Состояние группы; у автогруппы, сервера которой нет в подписке, — это, а не состояние порта."""
        if g.auto and g.pinned and self._win.ctrl.store.resolve(g) is None:
            return T.groups.auto_missing, RED
        return group_status(self._win.ctrl, g)

    def _common(self, g: Group) -> tuple[dict, str, str]:
        """Поля карточки и строки автогруппы (питание, правка порта), состояние и его тон."""
        status, tone = self._row_status(g)
        edit = self._port_edit if self._port_edit and self._port_edit.group_id == g.id else None
        return {
            "id": g.id, "name": group_title(g), "live": tone == GREEN, "enabled": g.enabled,
            "power_tone": GREY if not g.enabled else tone if tone in (RED, YELLOW) else ACCENT,
            "port": str(g.port) if g.port else "", "editing": bool(edit),
            "draft": edit.draft if edit else "", "port_error": edit.error if edit else "",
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

    def _auto(self, g: Group, speeds: dict[str, float]) -> dict:
        """Строка автогруппы. Сервера нет в подписке — красная строка, вместо адреса — когда обновлялась
        подписка, справа — «Сменить сервер»."""
        ctrl, store = self._win.ctrl, self._win.ctrl.store
        common, status, tone = self._common(g)
        srv = store.resolve(g)
        ref = g.pinned[0] if g.pinned else Ref("", "", "", g.name)
        cc, name = split_flag(srv.name if srv else ref.name)
        missing = srv is None
        source = source_title(ctrl, ref.sub_id)
        if missing and (sub := store.subscription(ref.sub_id)) and sub.updated:
            source = T.groups.sub_updated.format(sub=source, ago=ago(time.time() - sub.updated))
        ping, ping_tone = ping_text(ctrl.pings.ms.get(srv.id, False) if srv else False)
        apps = [self._app(r, speeds, r.id in (self._picked or ())) for r in store.rules_of(g)]
        stats = ctrl.ports.stats.get(g.port) if common["live"] else None
        return common | {
            "name": name or ref.name, "flag": flag(cc), "has_flag": bool(cc), "missing": missing,
            "power_tone": RED if missing else common["power_tone"],
            "expanded": g.id == self._open or self._picked is not None,
            "status": status, "status_tone": tone, "source": source, "listen": f"{_LOOPBACK}:",
            "address": _address(g), "ping": ping, "ping_tone": ping_tone,
            "chips": apps[:2], "apps": apps, "more": T.groups.more.format(n=len(apps) - 2) if len(apps) > 2 else "",
            "traffic": T.groups.down.format(speed=fmt_speed(stats["down"])) if stats else "",
            "drop": T.groups.drop_to.format(server=name or ref.name), "drop_port": f":{g.port}",
        }

    @staticmethod
    def _app(r: Rule, speeds: dict[str, float], checked: bool) -> dict:
        title = rule_title(r)
        return {"key": r.id, "name": title, "letter": title[:1].upper(), "hue": app_hue(title),
                "traffic": T.groups.down.format(speed=fmt_speed(speeds[r.id])) if r.id in speeds
                else T.groups.no_traffic, "checked": checked}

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

    def _head(self, g: Group, *parts: str) -> MenuHead:
        """Шапка меню: имя, состояние как на карточке, адрес порта и parts."""
        status, tone = self._row_status(g)
        return MenuHead(group_title(g), status, tone, " · ".join(x for x in (_address(g), *parts) if x))

    def _copy_addr(self, g: Group) -> Item | None:
        """«Копировать адрес ▸»: socks5 и http."""
        if not g.port:
            return None
        addr = _address(g)
        socks, http = f"socks5://{addr}", f"http://{addr}"
        return Item(T.groups.menu_copy_addr, [
            Item(T.groups.copy_socks.format(addr=addr), lambda: self._win.on_copy(socks), mono=True),
            Item(T.groups.copy_http.format(addr=addr), lambda: self._win.on_copy(http), mono=True),
        ], "copy")

    def _group_menu(self, g: Group) -> None:
        store = self._win.ctrl.store
        n = len(g.pinned)
        pinned = plural(n, T.groups.head_pinned_one, T.groups.head_pinned, T.groups.head_pinned).format(n=n)
        servers = " + ".join(x for x in (g.pinned and pinned, g.free and T.groups.head_free) if x) or T.status.empty
        self._win.menu([
            Item(T.section.check_ping, lambda: self._on_ping_all(g), "ping"),
            len(store.servers_of(g)) > 1 and Item(T.groups.menu_fastest, lambda: self._on_fastest(g), "fast"),
            Item(T.groups.menu_pin, lambda: self._on_pin_panel(g), "pin", panel=True),
            "-",
            self._copy_addr(g),
            Item(T.groups.menu_port if g.port else T.groups.menu_set_port, lambda: self._on_edit_port(g.id), "pencil",
                 str(g.port or "")),
            Item(T.groups.menu_rename, lambda: self._on_rename(g), "rename"),
            "-",
            Item(T.groups.menu_apps, lambda: self._on_apps(g), "apps",
                 T.groups.apps_hint.format(n=len(store.rules_of(g)))),
            "-",
            Item(T.groups.menu_delete, lambda: self._on_delete(g), "trash", danger=True),
        ], head=self._head(g, servers))

    def _auto_menu(self, g: Group) -> None:
        store = self._win.ctrl.store
        n = len(store.rules_of(g))
        autos = [x for x in store.auto_groups() if x is not g]
        merge = [Label(T.groups.merge_autos)] if autos else []
        merge += [Item(**self._auto_entry(x, False), action=lambda x=x: self._on_merge_auto(g, x)) for x in autos]
        if store.manual_groups():
            merge += ["-", Label(T.groups.merge_groups)]
        merge += [Item(**self._group_entry(x, True), action=lambda x=x: self._on_merge_group(g, x))
                  for x in store.manual_groups()]
        self._win.menu([
            Item(T.section.check_ping, lambda: self._on_ping_all(g), "ping"),
            Item(T.groups.change_server, lambda: self._on_server_panel(g), "swap", T.groups.for_all.format(n=n),
                 panel=True),
            Item(T.groups.menu_merge, merge, "merge"),
            "-",
            self._copy_addr(g),
            Item(T.groups.menu_port, lambda: self._on_edit_port(g.id), "pencil", str(g.port or "")),
            Item(T.groups.menu_make, lambda: self._on_make_group(g), "pin"),
            "-",
            Item(T.groups.menu_delete_auto, lambda: self._on_delete(g), "trash", danger=True),
        ], head=self._head(g, T.groups.head_auto, apps_text(n)))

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

    def auto_target(self) -> Group | None:
        """Раскрытая автогруппа на открытой вкладке «Автогруппы»: клик по списку серверов меняет её сервер."""
        g = self._group(self._open)
        return g if g and g.auto and self._win.ui.Groups.tab == "auto" else None

    def connect_auto(self, server: Server) -> None:
        if g := self.auto_target():
            self._on_auto_server(g.id, server)

    def _on_add(self) -> None:
        self._win.ctrl.add_group(T.groups.default_name)

    def _on_show_tab(self, key: str) -> None:
        """Смена вкладки завершает режим выбора и сворачивает автогруппу: клик по списку серверов снова — `connect`."""
        self._win.ui.Groups.tab = key
        if self._picked is not None:
            self._on_select_cancel()
        if self._open:
            self._open = ""
            self.refresh()
        self._win.servers.refresh_groups()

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
        if (g := self._group(group_id)) and g.port:
            self._win.on_copy(f"socks5://{_address(g)}")

    def _on_edit_port(self, group_id: str) -> None:
        """Правка порта в карточке или строке автогруппы; у группы без порта черновик — свободный порт."""
        if g := self._group(group_id):
            self._port_edit = _PortEdit(g.id, str(g.port or self._win.ctrl.free_port()))
            self.refresh()

    def _on_save_port(self, group_id: str, text: str) -> None:
        """Новый порт автогруппы делает её обычной группой: тост с отменой."""
        text = text.strip()
        g = self._group(group_id)
        was_auto, old = bool(g and g.auto), g.port if g else 0
        err = self._win.ctrl.set_port(group_id, int(text)) if text.isdigit() else T.groups.port_digits
        if err:
            self._port_edit = _PortEdit(group_id, text, err)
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
        if self._port_edit and self._port_edit.group_id == group_id:
            self._port_edit.error = ""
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

    def _on_fastest(self, g: Group) -> None:
        self._win.ctrl.fastest(g.id)

    def _on_pin_panel(self, g: Group) -> None:
        self._win.dialogs.pin_server(g, lambda s: self._on_pin_server(g, s))

    def _on_pin_server(self, g: Group, server: Server) -> None:
        self._win.ctrl.add_pinned(g.id, server)

    def _on_make_group(self, g: Group) -> None:
        """Новая группа выбрана и видна на вкладке «Группы»."""
        old = g.port
        self._win.ctrl.make_group(g.id)
        self._on_show_tab("groups")
        self._win.servers.refresh_groups()
        self._promoted(g, old)

    # --- автогруппы: сервер, приложения ---

    def _on_toggle(self, group_id: str) -> None:
        """Раскрыта одна автогруппа: раскрытие другой сворачивает прежнюю."""
        self._open = "" if self._open == group_id else group_id
        self._win.servers.refresh_groups()
        self.refresh()

    def _on_change_server(self, group_id: str) -> None:
        """Выбор сервера под кнопкой строки: место панели задала разметка (Dialogs.server-*)."""
        if g := self._group(group_id):
            self._on_server_panel(g)

    def _on_server_panel(self, g: Group) -> None:
        self._win.dialogs.auto_server(g, lambda s: self._on_auto_server(g.id, s), True)

    def _on_auto_server(self, group_id: str, server: Server) -> None:
        """Тост: «старый → новый» или «Объединено с …», у обоих «Вернуть»."""
        ctrl = self._win.ctrl
        old = group_title(g) if (g := self._group(group_id)) else ""
        if not (change := ctrl.set_auto_server(group_id, server)):
            return
        new = split_flag(server.name)[1] or server.name
        if ctrl.store.group(group_id):
            text = T.groups.server_changed.format(old=old, new=new)
        else:
            twin = ctrl.store.auto_group(server)
            text = T.groups.merged.format(name=new, port=twin.port)
            if self._open == group_id:
                self._open = twin.id
        self._win.toast(plain(text), GREEN, (T.section.revert, lambda: self._on_revert_auto(change)))

    def _on_revert_auto(self, change: AutoChange) -> None:
        """Прежний порт удалённой автогруппы занят — она вернулась с новым: тост об этом."""
        if moved := self._win.ctrl.revert_auto(change):
            self._win.toast("; ".join(T.groups.port_taken.format(old=old, name=group_title(g), port=g.port)
                                      for g, old in moved), YELLOW)

    def _auto_entry(self, g: Group, full: bool) -> dict:
        """Поля пункта автогруппы: флаг (без страны — глобус), сервер, «:порт · состояние · приложения» и пинг
        справа (full) или «:порт · N приложений»."""
        ctrl, store = self._win.ctrl, self._win.ctrl.store
        srv = store.resolve(g)
        cc, name = split_flag(srv.name if srv else g.name)
        rules = store.rules_of(g)
        if full:
            ping, tone = ping_text(ctrl.pings.ms.get(srv.id, False) if srv else False)
            detail = (f":{g.port}", self._row_status(g)[0], ", ".join(rule_title(r) for r in rules))
        else:
            ping, tone, detail = "", "", (f":{g.port}", apps_text(len(rules)))
        return {"text": plain(name or g.name), "flag": cc, "icon": "" if cc else "globe",
                "detail": plain(" · ".join(x for x in detail if x)), "right": ping, "right_tone": tone}

    def _group_entry(self, g: Group, apps: bool) -> dict:
        """Поля пункта обычной группы: точка состояния, имя, «рабочий сервер · :порт[ · N приложений]»."""
        ctrl = self._win.ctrl
        srv = ctrl.store.resolve(g)
        detail = (split_flag(srv.name)[1] if srv else T.status.empty, f":{g.port}" if g.port else "",
                  apps_text(len(ctrl.store.rules_of(g))) if apps else "")
        return {"text": plain(group_title(g)), "dot": GREEN if ctrl.group_up(g) else GREY,
                "detail": plain(" · ".join(x for x in detail if x))}

    def _move_items(self, rule_ids: list[str], skip: str, query: str = "") -> list[MenuItem]:
        """Куда перенести приложения: автогруппы (кроме skip; с поиском — подходящие под query),
        «Другой сервер… ▸», «В обычную группу ▸»."""
        store = self._win.ctrl.store
        autos = [g for g in store.auto_groups() if g.id != skip]
        shown = [g for g in autos if query.strip().lower() in group_title(g).lower()]
        groups = [Item(**self._group_entry(g, False), action=lambda g=g: self._on_move(rule_ids, g.id))
                  for g in store.manual_groups()]
        return [
            bool(autos) and Label(T.groups.to_auto),
            *[Item(**self._auto_entry(g, True), action=lambda g=g: self._on_move(rule_ids, g.id)) for g in shown],
            Item(T.groups.other_server, lambda: self._on_move_panel(rule_ids, skip), "swap", panel=True),
            Item(T.groups.to_group, groups, "grid"),
        ]

    def _app_items(self, group_id: str, rule_id: str, query: str = "") -> list[MenuItem]:
        """Меню приложения: другие автогруппы — перенос в один клик, затем выбор нескольких и «Убрать правило»."""
        return [
            *self._move_items([rule_id], group_id, query),
            "-",
            Item(T.groups.select_many, lambda: self._on_select_start(rule_id), "select"),
            Item(T.groups.app_remove, lambda: self._on_app_remove(rule_id), "close", T.groups.app_remove_hint,
                 danger=True),
        ]

    def _searchable(self, skip: str) -> bool:
        """Автогрупп в меню столько, что над ними нужен поиск."""
        return sum(g.id != skip for g in self._win.ctrl.store.auto_groups()) >= _SEARCH_FROM

    def _on_app_menu(self, group_id: str, rule_id: str) -> None:
        if not self._group(group_id) or not (r := self._win.ctrl.store.rule(rule_id)):
            return
        search = (lambda q: self._on_app_search(group_id, rule_id, q)) if self._searchable(group_id) else None
        self._win.menu(self._app_items(group_id, rule_id), rule_title(r), search=search)

    def _on_app_search(self, group_id: str, rule_id: str, query: str) -> list[MenuItem]:
        return self._app_items(group_id, rule_id, query)

    def _on_move_panel(self, rule_ids: list[str], group_id: str) -> None:
        """«Другой сервер…»: у одной автогруппы — сначала быстрые, без неё — серверы по подпискам."""
        self._win.dialogs.auto_server(self._group(group_id), lambda s: self._on_move_server(rule_ids, s), False)

    def _on_move_server(self, rule_ids: list[str], server: Server) -> None:
        ctrl = self._win.ctrl
        if change := ctrl.move_to_server(rule_ids, server):
            self._moved(change, ctrl.store.auto_group(server))

    def _on_move(self, rule_ids: list[str], group_id: str) -> None:
        if change := self._win.ctrl.move_apps(rule_ids, group_id):
            self._moved(change, self._group(group_id))

    def _on_drop(self, rule_id: str, group_id: str) -> None:
        """Бросок чипа: вне автогруппы и на свою — ничего."""
        r = self._win.ctrl.store.rule(rule_id)
        if group_id and r and r.group_id != group_id:
            self._on_move([rule_id], group_id)
        else:
            self.refresh()  # строки не обновлялись, пока тянули

    def _on_drop_new(self, rule_id: str) -> None:
        """Бросок на пустое место: выбор сервера, приложение — в его автогруппу (новую, если её нет)."""
        self.refresh()
        if self._win.ctrl.store.rule(rule_id):
            self._win.dialogs.auto_server(None, lambda s: self._on_move_server([rule_id], s), False)

    def _moved(self, change: AutoChange, target: Group | None) -> None:
        """Тост переноса: «exe → цель», с удалённым источником, «Перенесено N приложений → цель». Режим выбора
        завершается."""
        store = self._win.ctrl.store
        self._picked = None
        name = group_title(target) if target else ""
        apps = [rule_title(r) for rule_id, *_ in change.targets if (r := store.rule(rule_id))]
        gone = [group_title(old) for _, old in change.groups if not store.group(old.id)]
        if len(apps) > 1:
            text = T.groups.moved_n.format(apps=apps_text(len(apps)), target=name)
        elif gone:
            text = T.groups.moved_gone.format(what=apps[0], target=name, source=gone[0])
        else:
            text = T.groups.moved.format(what=apps[0] if apps else "", target=name)
        self._win.toast(plain(text), GREEN, (T.section.revert, lambda: self._on_revert_auto(change)))
        self.refresh()

    # --- объединение ---

    def _on_merge_auto(self, source: Group, target: Group) -> None:
        self._win.dialogs.merge(target, source, self._on_merged)

    def _on_merged(self, keep: Group, gone: Group) -> None:
        """Все приложения — в оставшуюся автогруппу, вторая удаляется."""
        ctrl = self._win.ctrl
        if change := ctrl.move_apps([r.id for r in ctrl.store.rules_of(gone)], keep.id):
            text = T.groups.merged_with.format(gone=group_title(gone), keep=group_title(keep))
            self._win.toast(plain(text), GREEN, (T.section.revert, lambda: self._on_revert_auto(change)))

    def _on_merge_group(self, auto: Group, group: Group) -> None:
        """Сразу: все правила — на группу, автогруппа удаляется, группа не меняется."""
        ctrl = self._win.ctrl
        if change := ctrl.move_apps([r.id for r in ctrl.store.rules_of(auto)], group.id):
            text = T.groups.moved.format(what=group_title(auto), target=group_title(group))
            self._win.toast(plain(text), GREEN, (T.section.revert, lambda: self._on_revert_auto(change)))

    # --- режим выбора ---

    def _on_select_start(self, rule_id: str) -> None:
        """Все автогруппы раскрыты, у приложений флажки; это приложение уже отмечено."""
        self._picked = {rule_id}
        self.refresh()

    def _on_pick_app(self, rule_id: str) -> None:
        if self._picked is not None:
            self._picked ^= {rule_id}
            self.refresh()

    def _on_select_cancel(self) -> None:
        self._picked = None
        self.refresh()

    def _on_select_move(self) -> None:
        """«Перенести в ▾»: все автогруппы, «Другой сервер… ▸», «В обычную группу ▸»; приложения, уже стоящие
        в цели, пропускаются."""
        if not self._picked:
            return
        ids = [r.id for r in self._win.ctrl.store.rules if r.id in self._picked]
        search = (lambda q: self._on_select_search(ids, q)) if self._searchable("") else None
        self._win.menu(self._move_items(ids, ""), search=search)

    def _on_select_search(self, rule_ids: list[str], query: str) -> list[MenuItem]:
        return self._move_items(rule_ids, "", query)

    def _on_app_remove(self, rule_id: str) -> None:
        """Без подтверждения: тост с «Вернуть»."""
        r = self._win.ctrl.store.rule(rule_id)
        if r and (change := self._win.ctrl.remove_app(rule_id)):
            self._win.toast(T.groups.app_removed.format(app=rule_title(r)), GREEN,
                            (T.section.revert, lambda: self._on_revert_auto(change)))

    def _on_add_app(self, group_id: str) -> None:
        """«+ Приложение»: из запущенных или файл exe (на Windows)."""
        self._win.menu([
            Item(T.rule_dialog.running, lambda: self._on_pick_running(group_id), "apps"),
            winapi.IS_WINDOWS and Item(T.rule_dialog.browse, lambda: self._on_browse_exe(group_id), "plus"),
        ])

    def _on_pick_running(self, group_id: str) -> None:
        self._win.dialogs.pick_app(lambda exe: self._on_app_picked(group_id, exe))

    def _on_browse_exe(self, group_id: str) -> None:
        self._win.pick_file(T.groups.add_app, [(T.rule_dialog.exe_files, "*.exe"), (T.settings.all_files, "*.*")],
                            lambda path: self._on_app_picked(group_id, PureWindowsPath(path).name))

    def _on_app_picked(self, group_id: str, exe: str) -> None:
        """Правило у приложения уже было — тост «exe: было → автогруппа»."""
        ctrl = self._win.ctrl
        old = ctrl.app_rule(exe)
        before = rule_target(ctrl, old)["target"] if old else ""
        if (rule := ctrl.add_app(group_id, exe)) and old:
            new = rule_target(ctrl, rule)["target"]
            self._win.toast(plain(T.groups.app_moved.format(app=exe, old=before, new=new)), GREEN)

    def _on_open_rules(self) -> None:
        self._win.show_rules("")

    def _on_rename(self, g: Group) -> None:
        self._win.dialogs.rename(g, self._on_save_name)

    def _on_save_name(self, group_id: str, name: str) -> str:
        return self._win.ctrl.rename_group(group_id, name)

    def _on_apps(self, g: Group) -> None:
        self._win.show_rules(g.id)

    def _on_delete(self, g: Group) -> None:
        port = T.groups.delete_port.format(port=g.port) if g.port else ""
        if g.auto:
            n = len(self._win.ctrl.store.rules_of(g))
            title = T.groups.delete_auto_title.format(name=group_title(g))
            apps = plural(n, T.groups.of_app, T.groups.of_apps, T.groups.of_apps)
            text = port + T.groups.delete_auto_apps.format(n=n, apps=apps)
        else:
            title, text = T.groups.delete_title.format(name=group_title(g)), port + T.groups.delete_apps
        self._win.confirm(title, text, lambda: self._on_delete_confirmed(g))

    def _on_delete_confirmed(self, g: Group) -> None:
        self._win.ctrl.remove_group(g.id)
