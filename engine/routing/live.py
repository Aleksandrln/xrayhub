"""План маршрутизации в работающем sing-box — без перезапуска.

Правка условий — запись файла rule-set (sing-box перечитывает сам), смена цели — Clash API (selector) и пользователи
хаба xray (до применения плана). Открытые соединения, путь которых изменился, закрывает Reconnect; сеансы отказа UDP
(layout.REFUSE) программы, ставшей известной, — known.

При переходе сначала заполняются новые слоты, потом очищаются старые: трафик правила всегда идёт по прежнему
или по новому плану, мимо обоих не проходит.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Protocol

from engine.singbox import layout
from engine.singbox.layout import KNOWN, OTHERS, REVIVE, Slot, allow_tag, block_tag
from engine.singbox.match import process_name
from engine.singbox.rules import MATCH_ALL
from engine.singbox.rulesets import RuleSetFiles
from .plan import BLOCK, DIRECT, Entry, Plan
from .reconnect import Reconnect

# с после записи rule-set: sing-box перечитывает его через ~0,1–0,2 с (100 мс без изменений и разбор), соединения
# закрываются после. Сеансы отказа UDP — на _REFUSED_AT и снова на _RELOAD (не успел — сеанс снова в отказе),
# остальные — на _RELOAD.
_REFUSED_AT, _RELOAD = 0.3, 1.0
ANY_PROCESS = [{"process_path_regex": [".*"]}]  # KNOWN, когда отказ неизвестным выключен: известна любая


class _Api(Protocol):
    def select(self, selector: str, outbound: str) -> None: ...

    def connections(self) -> dict: ...

    def disconnect(self, conn_id: str = "") -> None: ...


class LiveRules:
    """Файлы и selector работающего sing-box; методы — из одного потока (однопоточный пул)."""

    def __init__(self, folder: Path) -> None:
        self._files = RuleSetFiles(folder)
        self._live: Plan | None = None    # применённый
        self._selected: dict[Slot, str] = {}  # слот → выбранный outbound selector; нет — неизвестен
        self._rewritten = False  # файл rule-set изменился в текущем apply
        self._known: list[dict] = ANY_PROCESS  # условия KNOWN: пишутся и в новый набор файлов (restart)
        self._revive: list[dict] = []  # условия REVIVE: так же
        self._reconnect = Reconnect()

    def restart(self, plan: Plan) -> None:
        """Перед запуском sing-box с раскладкой plan: все файлы заново, выбор selector неизвестен."""
        self._files.open(plan.layout.gen)
        self._files.write(KNOWN, self._known)
        self._files.write(REVIVE, self._revive)
        for s in plan.layout.keys:
            self._write(s, plan.entries.get(s))
        self._live, self._selected = plan, {}
        self._reconnect.reset()

    def apply(self, plan: Plan, api: _Api | None, switched: set[int] | frozenset[int] = frozenset()) -> None:
        """От применённого плана к plan той же раскладки. api None — sing-box не работает: только файлы, selector
        выставит select при запуске. В конце — всё, что не записалось и не выбралось прежде (OSError, ClashError),
        затем закрываются соединения, путь которых изменился; switched — порты, где ядро сменило сервер."""
        prev = self._live
        old = prev.entries if prev else {}
        self._live, self._rewritten = plan, False
        for s in plan.layout.keys:
            if (e := plan.entries.get(s)) and e != old.get(s):
                self._fill(s, old.get(s), e, api)
        for s in plan.layout.keys:
            if s in old and s not in plan.entries:
                self._write(s, None)
        for s in plan.layout.keys:
            self._write(s, e := plan.entries.get(s))
            if e:
                self._select(api, s, e)
        if api and prev and (prev.entries != plan.entries or switched):
            if self._rewritten:
                time.sleep(_REFUSED_AT)
                self._reconnect.refused(plan, api)
                time.sleep(_RELOAD - _REFUSED_AT)
            self._reconnect.close(prev, plan, api, switched)
        self._reconnect.applied(old, plan)

    def known(self, conds: list[dict], api: _Api | None, added: set[str] | None) -> None:
        """Условия KNOWN — известные программы (sing-box перечитает файл сам). added — имена exe, ставшие известными
        (None — любая): их сеансы отказа UDP закрываются, когда sing-box перечитал файл (_REFUSED_AT и _RELOAD), —
        следующий пакет идёт по правилам. OSError — файл не записан (набора файлов ещё нет — запишет restart)."""
        self._known = conds
        if not self._live:
            return
        self._files.write(KNOWN, conds)
        if api and added != set() and self._refused(api, added):
            for wait in (_REFUSED_AT, _RELOAD - _REFUSED_AT):
                time.sleep(wait)
                for c in self._refused(api, added):
                    api.disconnect(c["id"])

    def revive(self, on: bool) -> None:
        """UDP «Блокировать» — в REFUSE (сеанс закроется при снятии блокировки) или reject. OSError — файл
        не записан."""
        self._revive = [MATCH_ALL] if on else []
        if self._live:
            self._put(REVIVE, self._revive)

    @staticmethod
    def _refused(api: _Api, names: set[str] | None) -> list[dict]:
        return [c for c in api.connections().get("connections") or [] if (c.get("chains") or [""])[0] == layout.REFUSE
                and (names is None or process_name(c.get("metadata") or {}) in names)]

    def select(self, api: _Api) -> None:
        """sing-box запущен: selector всех слотов — по применённому плану."""
        self._selected = {}
        for s, e in (self._live.entries.items() if self._live else ()):
            self._select(api, s, e)

    def _fill(self, s: Slot, old: Entry | None, new: Entry, api: _Api | None) -> None:
        """Промежуточный шаг — прежние условия с новым выходом или новые с прежним — мимо прокси не ведёт:
        на direct сначала условия, через прокси — сначала выход; блокировка ставится до снятия условий."""
        if new.target == BLOCK:
            self._select(api, s, new)
            self._put(block_tag(s), new.rules)
            self._write_allow(s, [])
            return
        if old and old.target != BLOCK and new.target == DIRECT:
            self._write_allow(s, new.rules)
            self._select(api, s, new)
        else:
            self._select(api, s, new)
            self._write_allow(s, new.rules)
        self._put(block_tag(s), [])

    def _write(self, s: Slot, e: Entry | None) -> None:
        self._put(block_tag(s), e.rules if e and e.target == BLOCK else [])
        self._write_allow(s, e.rules if e and e.target != BLOCK else [])

    def _write_allow(self, s: Slot, conds: list[dict]) -> None:
        if s != OTHERS:  # у «Все остальные» вместо rule-set — final
            self._put(allow_tag(s), conds)

    def _put(self, tag: str, conds: list[dict]) -> None:
        self._rewritten |= self._files.write(tag, conds)

    def _select(self, api: _Api | None, s: Slot, e: Entry) -> None:
        """У блокирующего правила — xr: у его пользователя в хабе нет порта, и соединение по прежним условиям,
        пока sing-box не перечитал файлы, тоже блокируется."""
        if api is None:
            return
        lay = self._live.layout
        out = layout.DIRECT if e.target == DIRECT else lay.xr(s)
        if self._selected.get(s) == out:
            return
        self._selected.pop(s, None)
        api.select(lay.sel(s), out)
        self._selected[s] = out
