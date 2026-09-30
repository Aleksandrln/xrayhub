"""Модальные диалоги."""
from __future__ import annotations

import re
import tkinter as tk
import uuid
from dataclasses import replace
from pathlib import Path
from tkinter import filedialog
from typing import TYPE_CHECKING, Callable

from app.models import DEFAULT_UA, PORT, Group, Rule, Subscription
from common import winapi
from common.parser.parse import subscription_url
from engine.singconf import BLOCK, DIRECT
from .kit.texts import T
from .kit.theme import CARD, MUTED, PANEL, RED, ROW_HOVER, px
from .kit.widgets import Form, Line, ScrollFrame, TextBox, bind_tree, button, combo, entry, frame, label, switch
from .present import action_name, port_choice, source_title

if TYPE_CHECKING:
    from app.controller import Controller


class _Modal(tk.Toplevel):
    def __init__(self, master, title: str, width: int = 460) -> None:
        super().__init__(master, bg=PANEL)
        self.title(title)
        self.resizable(False, False)
        self.transient(master)
        winapi.dark_title_bar(self)
        self._body = Form(self, wrap=px(width - 50))
        self._body.pack(fill="both", expand=True, padx=px(18), pady=px(16))
        self.minsize(px(width), 1)
        self.geometry(f"+{master.winfo_rootx() + px(120)}+{master.winfo_rooty() + px(90)}")
        self.after(60, self._on_shown)
        self.bind("<Escape>", self._on_cancel)

    def _on_shown(self) -> None:
        try:
            self.grab_set()
            self.focus_force()
        except Exception:  # noqa: BLE001 — окно ещё не отображено
            self.after(60, self._on_shown)

    def _on_cancel(self, _e=None) -> None:
        self.destroy()

    def _field(self, text: str, value: str = "", hint: str = "") -> tk.Widget:
        return self._body.field(text, entry(self._body, value), hint)

    def _buttons(self, ok_text: str, on_ok: Callable[[], None]) -> None:
        self._error = self._body.put(self._body.note("", 9, RED), pady=px(4, 0))
        bar = self._body.put(frame(self._body), "e", pady=px(8, 0))
        button(bar, T.dialog.cancel, self._on_cancel).pack(side="left", padx=px(0, 8))
        button(bar, ok_text, on_ok, "accent").pack(side="left")
        self.bind("<Return>", lambda _e: on_ok())


class SubscriptionDialog(_Modal):
    """Добавление/редактирование подписки. on_save получает новую подписку или копию sub с тем же id."""

    def __init__(self, master, on_save: Callable[[Subscription], None], sub: Subscription | None = None) -> None:
        super().__init__(master, T.sub_dialog.title_edit if sub else T.sub_dialog.title_new)
        self._on_save, self._sub = on_save, sub
        self._url = self._field(T.sub_dialog.url, sub.url if sub else "", T.sub_dialog.url_hint)
        self._sub_name = self._field(T.sub_dialog.name, sub.name if sub else "", T.sub_dialog.name_hint)
        self._ua = self._field(T.sub_dialog.ua, sub.user_agent if sub else DEFAULT_UA, T.sub_dialog.ua_hint)
        self._hwid = self._field(T.sub_dialog.hwid, sub.hwid if sub else "", T.sub_dialog.hwid_hint)
        self._body.put(button(self._body, T.sub_dialog.hwid_generate, self._on_generate_hwid))
        self._buttons(T.dialog.save if sub else T.dialog.add, self._on_ok)
        self._url.focus_set()

    def _on_generate_hwid(self) -> None:
        self._hwid.delete(0, "end")
        self._hwid.insert(0, uuid.uuid4().hex[:16])

    def _on_ok(self) -> None:
        raw = self._url.get().strip()
        url = subscription_url(raw) or (raw if raw.startswith(("http://", "https://")) else "")
        if not url:
            self._error.configure(text=T.sub_dialog.url_error)
            return
        name, ua, hwid = self._sub_name.get().strip(), self._ua.get().strip() or DEFAULT_UA, self._hwid.get().strip()
        if self._sub:
            sub = replace(self._sub, name=name or self._sub.name, url=url, user_agent=ua, hwid=hwid)
        else:
            sub = Subscription(name, url, ua, hwid)
        self._on_save(sub)
        self.destroy()


class LinksDialog(_Modal):
    """Вставка ссылок vless://, vmess://, ss://, trojan:// или xray-JSON."""

    def __init__(self, master, on_add: Callable[[str], int], initial: str = "") -> None:
        super().__init__(master, T.links_dialog.title, width=560)
        self._on_add = on_add
        self._input = self._body.field(T.links_dialog.prompt, TextBox(self._body, width=1, height=12)).text
        self._input.insert("1.0", initial)
        self._buttons(T.dialog.add, self._on_ok)
        self.unbind("<Return>")
        self._input.focus_set()

    def _on_ok(self) -> None:
        n = self._on_add(self._input.get("1.0", "end"))
        if n:
            self.destroy()
        else:
            self._error.configure(text=T.links_dialog.nothing)


class PortDialog(_Modal):
    """on_apply(порт) → '' или текст ошибки, который показывается в диалоге."""

    def __init__(self, master, port: int, on_apply: Callable[[int], str]) -> None:
        super().__init__(master, T.port_dialog.title, width=300)
        self._on_apply = on_apply
        self._port = self._field(T.port_dialog.port, str(port))
        self._buttons(T.port_dialog.apply, self._on_ok)
        self._port.focus_set()
        self._port.select_range(0, "end")

    def _on_ok(self) -> None:
        try:
            port = int(self._port.get())
        except ValueError:
            self._error.configure(text=T.port_dialog.error)
            return
        if err := self._on_apply(port):
            self._error.configure(text=err)
        else:
            self.destroy()


class GroupDialog(_Modal):
    """Имя группы и подписки, входящие в неё целиком. on_save(id группы или "", имя, sub_id подписок)."""

    def __init__(self, master, ctrl: "Controller", on_save: Callable[[str, str, list[str]], None],
                 group: Group | None = None) -> None:
        super().__init__(master, T.group_dialog.title_edit if group else T.group_dialog.title_new)
        self._on_save, self._group = on_save, group
        self._name_entry = self._field(T.group_dialog.name, group.name if group else "", T.group_dialog.name_hint)
        whole = {m.sub_id for m in group.members if not m.server_id} if group else set()
        self._subs: dict[str, tk.BooleanVar] = {}
        self._body.put(self._body.note(T.group_dialog.subs))
        for sid in ctrl.store.sources():
            row = self._body.put(frame(self._body), "ew", pady=px(2, 0))
            self._subs[sid] = var = tk.BooleanVar(value=sid in whole)
            switch(row, var).pack(side="left")
            Line(row, source_title(ctrl, sid)).pack(side="left", fill="x", expand=True, padx=px(6, 0))
        self._body.put(self._body.note(T.group_dialog.subs_hint, 9, MUTED), pady=px(6, 0))
        self._buttons(T.dialog.save if group else T.dialog.add, self._on_ok)
        self._name_entry.focus_set()

    def _on_ok(self) -> None:
        subs = [sid for sid, var in self._subs.items() if var.get()]
        self._on_save(self._group.id if self._group else "", self._name_entry.get().strip(), subs)
        self.destroy()


def _split(text: str) -> list[str]:
    return [x for x in re.split(r"[\s,;]+", text) if x]


class RuleDialog(_Modal):
    """Правило маршрутизации. on_save получает новое правило или копию rule с тем же id."""

    def __init__(self, master, ctrl: "Controller", on_save: Callable[[Rule], None], rule: Rule | None = None) -> None:
        super().__init__(master, T.rule_dialog.title_edit if rule else T.rule_dialog.title_new, width=560)
        self._ctrl, self._on_save, self._orig = ctrl, on_save, rule or Rule()
        r = self._orig
        self._rule_name = self._field(T.rule_dialog.name, r.name)
        self._procs = self._body.field(T.rule_dialog.processes, TextBox(self._body, width=1, height=5),
                                       T.rule_dialog.processes_hint).text
        self._procs.insert("1.0", "\n".join(r.processes))
        bar = self._body.put(frame(self._body), pady=px(0, 8))
        button(bar, T.rule_dialog.browse, self._on_browse).pack(side="left", padx=px(0, 6))
        button(bar, T.rule_dialog.running, self._on_running).pack(side="left")
        self._domains = self._field(T.rule_dialog.domains, ", ".join(r.domains), T.rule_dialog.domains_hint)
        self._ip = self._field(T.rule_dialog.ip, ", ".join(r.ip_cidr), T.rule_dialog.ip_hint)
        self._ports = self._field(T.rule_dialog.ports, ", ".join(map(str, r.ports)), T.rule_dialog.ports_hint)

        # (action, port_id) в порядке пунктов списка
        self._choices = [(DIRECT, ""), (BLOCK, "")] + [(PORT, b.id) for b in sorted(ctrl.store.bindings,
                                                                                   key=lambda b: b.port)]
        self._names = [action_name(DIRECT), action_name(BLOCK)] + [
            port_choice(ctrl, b) for b in sorted(ctrl.store.bindings, key=lambda b: b.port)]
        current = (r.action, r.port_id if r.action == PORT else "")
        self._action = tk.StringVar(value=self._names[self._choices.index(current)] if current in self._choices else "")
        box = combo(self._body, self._names, self._action)
        box.bind("<<ComboboxSelected>>", self._on_action)
        self._body.field(T.rule_dialog.action, box)
        self._down = tk.StringVar(value=action_name(r.on_port_down))
        self._down_box = self._body.field(T.rule_dialog.on_port_down,
                                          combo(self._body, [action_name(BLOCK), action_name(DIRECT)], self._down),
                                          stretch=False)
        self._buttons(T.dialog.save if rule else T.dialog.add, self._on_ok)
        self.unbind("<Return>")  # Enter в списке приложений — новая строка
        self._on_action()
        self._rule_name.focus_set()

    def _on_action(self, _e=None) -> None:
        action, _ = self._selected()
        self._down_box.state(["!disabled" if action == PORT else "disabled"])

    def _selected(self) -> tuple[str, str]:
        """(action, port_id); ("", "") — ничего не выбрано (порт правила удалён)."""
        value = self._action.get()
        return self._choices[self._names.index(value)] if value in self._names else ("", "")

    def _on_browse(self) -> None:
        path = filedialog.askopenfilename(parent=self, filetypes=[(T.rule_dialog.exe_files, "*.exe"),
                                                                  (T.settings.all_files, "*")])
        if path:
            self._on_pick(Path(path).name)

    def _on_running(self) -> None:
        _ProcessDialog(self, self._on_pick)

    def _on_pick(self, name: str) -> None:
        lines = [x.strip() for x in self._procs.get("1.0", "end").splitlines() if x.strip()]
        if name.lower() not in {x.lower() for x in lines}:
            lines.append(name)
        self._procs.delete("1.0", "end")
        self._procs.insert("1.0", "\n".join(lines))

    def _on_ok(self) -> None:
        action, port_id = self._selected()
        if not action:
            self._error.configure(text=T.rule_dialog.no_action)
            return
        ports = [int(p) if p.isdigit() else p for p in _split(self._ports.get())]
        domains = [d.lower().removeprefix("*") for d in _split(self._domains.get())]
        rule = replace(self._orig, name=self._rule_name.get().strip(),
                       processes=[x.strip().strip('"') for x in self._procs.get("1.0", "end").splitlines()
                                  if x.strip().strip('"')],
                       domains=domains, ip_cidr=_split(self._ip.get()), ports=ports, action=action, port_id=port_id,
                       on_port_down=BLOCK if self._down.get() == action_name(BLOCK) else DIRECT)
        if err := self._ctrl.check_rule(rule):
            self._error.configure(text=err)
            return
        self._on_save(rule)
        self.destroy()


class _ProcessDialog(_Modal):
    """Выбор приложения из запущенных: клик — on_pick(имя exe)."""

    def __init__(self, master, on_pick: Callable[[str], None]) -> None:
        super().__init__(master, T.proc_dialog.title, width=520)
        self._on_pick_cb = on_pick
        found: dict[str, tuple[str, str]] = {}  # имя в нижнем регистре → (имя, путь)
        for name, path in winapi.processes():
            if name and (name.lower() not in found or path and not found[name.lower()][1]):
                found[name.lower()] = (name, path)
        self._procs = sorted(found.values(), key=lambda x: x[0].lower())
        self._search = self._body.put(entry(self._body, placeholder=T.proc_dialog.search), "ew", pady=px(0, 8))
        self._search.bind("<KeyRelease>", self._on_search)
        holder = self._body.put(frame(self._body, width=px(480), height=px(360)), "ew")
        holder.pack_propagate(False)
        self._list = ScrollFrame(holder, bg=CARD)
        self._list.pack(fill="both", expand=True)
        self._on_search()
        self._search.focus_set()

    def _on_search(self, _e=None) -> None:
        for w in self._list.body.winfo_children():
            w.destroy()
        q = self._search.get().strip().lower()
        shown = [p for p in self._procs if q in p[0].lower() or q in p[1].lower()]
        for name, path in shown:
            row = frame(self._list.body, cursor="hand2")
            row.pack(fill="x")
            label(row, name, anchor="w").pack(fill="x", padx=px(10), pady=px(4, 0))
            label(row, path or "—", 9, MUTED, anchor="w").pack(fill="x", padx=px(10), pady=px(0, 4))
            bind_tree(row, "<Button-1>", lambda _e, n=name: self._on_pick(n))
            bind_tree(row, "<Enter>", lambda _e, r=row: self._on_hover(r, ROW_HOVER))
            bind_tree(row, "<Leave>", lambda _e, r=row: self._on_hover(r, CARD))
        if not shown:
            label(self._list.body, T.proc_dialog.empty, 9, MUTED).pack(anchor="w", padx=px(10), pady=px(10))

    def _on_hover(self, row: tk.Frame, bg: str) -> None:
        for w in (row, *row.winfo_children()):
            w.configure(bg=bg)

    def _on_pick(self, name: str) -> None:
        self._on_pick_cb(name)
        self.destroy()
