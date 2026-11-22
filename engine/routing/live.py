"""План маршрутизации в работающем sing-box — без перезапуска.

Правка условий — запись файла rule-set (sing-box перечитывает сам), смена цели — Clash API (selector) и пользователи
хаба xray (до применения плана). Открытое соединение, путь которого по новому плану другой, закрывается: приложение
откроет его заново по новому плану.

При переходе сначала заполняются новые слоты, потом очищаются старые: трафик правила всегда идёт по прежнему
или по новому плану, мимо обоих не проходит.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Protocol

from engine.singbox import layout, rules
from engine.singbox.layout import OTHERS, Slot, allow_tag, block_tag
from engine.singbox.rulesets import RuleSetFiles
from .plan import BLOCK, DIRECT, Entry, Plan

_RELOAD = 1.0  # с: sing-box перечитывает изменённый файл rule-set (~0,5 с); соединения закрываются после


class _Api(Protocol):
    def select(self, selector: str, outbound: str) -> None: ...

    def connections(self) -> dict: ...

    def disconnect(self, conn_id: str = "") -> None: ...


def _target_of(plan: Plan, meta: dict) -> int | str | None:
    """Цель соединения по плану: первое правило в порядке слотов, под условия которого оно подходит; None —
    условие раньше подходящего не проверить."""
    for s in plan.layout.keys:
        if (e := plan.entries.get(s)) is None:
            continue
        if (ok := rules.matches(e.rules, meta)) is None:
            return None
        if ok:
            return e.target
    return None


class LiveRules:
    """Файлы и selector работающего sing-box; методы — из одного потока (однопоточный пул)."""

    def __init__(self, folder: Path) -> None:
        self._files = RuleSetFiles(folder)
        self._live: Plan | None = None    # применённый
        self._selected: dict[Slot, str] = {}  # слот → выбранный outbound selector; нет — неизвестен
        self._rewritten = False  # файл rule-set изменился в текущем apply
        # слот, правило которого ушло, → его цель: открытые соединения слота, оставшиеся на ней, ещё проверяются
        self._gone: dict[Slot, int | str] = {}

    def restart(self, plan: Plan) -> None:
        """Перед запуском sing-box с раскладкой plan: все файлы заново, выбор selector неизвестен."""
        self._files.open(plan.layout.gen)
        for s in plan.layout.keys:
            self._write(s, plan.entries.get(s))
        self._live, self._selected, self._gone = plan, {}, {}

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
                time.sleep(_RELOAD)
            self._reconnect(prev, plan, api, switched)
        self._gone = {s: t for s, t in (self._gone | {s: e.target for s, e in old.items()}).items()
                      if s not in plan.entries}

    def select(self, api: _Api) -> None:
        """sing-box запущен: selector всех слотов — по применённому плану."""
        self._selected = {}
        for s, e in (self._live.entries.items() if self._live else ()):
            self._select(api, s, e)

    def _reconnect(self, old: Plan, new: Plan, api: _Api, switched: set[int] | frozenset[int]) -> None:
        """Закрыть открытые соединения, чья цель по new другая, чем та, по которой они идут, или порт, где ядро
        сменило сервер. Цель соединения — по chains: direct или порт правила его слота в old (правило ушло, а
        соединение осталось на той же цели — по _gone). Цель по new — первое правило new, под условия которого
        соединение подходит (rules.matches); не проверить (нет пути процесса) — правило слота, если оно не изменилось,
        иначе соединение закрывается."""
        for c in api.connections().get("connections") or []:
            chains = c.get("chains") or []
            if (slot := old.layout.slot_of(chains)) is None:
                continue
            e = old.entries.get(slot)
            if (target := e.target if e else self._gone.get(slot)) is None:
                continue
            actual = DIRECT if chains[0] == layout.DIRECT else target if isinstance(target, int) else None
            want = _target_of(new, c.get("metadata") or {})
            if want is None and e and new.entries.get(slot) == e:
                want = target
            if want is None or want != actual or actual in switched:
                api.disconnect(c["id"])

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
