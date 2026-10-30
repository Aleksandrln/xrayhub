"""План маршрутизации в работающем sing-box — без перезапуска.

Правка условий — запись файла rule-set (sing-box перечитывает сам), смена цели — Clash API (selector) и правила
хаба xray (adrules, до применения плана). Открытые соединения остаются на прежней цели, кроме тех, что закрывает
reconnect (Settings.reconnect): приложение откроет их заново по новому плану.

При переходе сначала заполняются новые слоты, потом очищаются старые: трафик правила всегда идёт по прежнему
или по новому плану, мимо обоих не проходит.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Protocol

from engine.singbox import layout
from engine.singbox.layout import OTHERS, Slot, allow_tag, block_tag
from engine.singbox.rulesets import RuleSetFiles
from .plan import BLOCK, DIRECT, Entry, Plan

# Settings.reconnect — какие открытые соединения закрываются при смене плана: соединения правила, ставшего BLOCK, —
# всегда; TARGET — правила, у которого сменилась цель; ALL — все, у кого по новым условиям другая цель
KEEP, TARGET, ALL = "keep", "target", "all"
_RELOAD_WAIT = 1.0  # секунд: sing-box перечитывает изменённый rule-set за ~0.5 с, об этом не сообщает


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

    def restart(self, plan: Plan) -> None:
        """Перед запуском sing-box с раскладкой plan: все файлы заново, выбор selector неизвестен."""
        self._files.open(plan.layout.gen)
        for s in plan.layout.keys:
            self._write(s, plan.entries.get(s))
        self._live, self._selected = plan, {}

    def apply(self, plan: Plan, api: _Api | None, reconnect: str = KEEP) -> None:
        """От применённого плана к plan той же раскладки. api None — sing-box не работает: только файлы, selector
        выставит select при запуске. В конце — всё, что не записалось и не выбралось прежде (OSError, ClashError),
        затем закрываются соединения по reconnect."""
        prev = self._live
        old = prev.entries if prev else {}
        self._live = plan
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
        if api and prev:
            self._reconnect(prev, plan, api, reconnect)

    def select(self, api: _Api) -> None:
        """sing-box запущен: selector всех слотов — по применённому плану."""
        self._selected = {}
        for s, e in (self._live.entries.items() if self._live else ()):
            self._select(api, s, e)

    def _reconnect(self, old: Plan, new: Plan, api: _Api, mode: str) -> None:
        """Закрыть открытые соединения, которым по new положена другая цель, чем та, по которой они идут.
        Цель соединения — по chains: direct или порт его правила в old. ALL сверяет с условиями new — после того,
        как sing-box перечитает файлы; BLOCK и смена цели действуют сразу: selector и хаб xray меняются без задержки."""
        before = {e.rule_id: e.target for e in old.entries.values()}
        after = {e.rule_id: e.target for e in new.entries.values()}
        if mode == ALL:
            if old.entries == new.entries:
                return
            if any(_files(old.entries.get(s)) != _files(new.entries.get(s)) for s in new.layout.keys):
                time.sleep(_RELOAD_WAIT)
        elif not any(r in after and after[r] != t and (mode == TARGET or after[r] == BLOCK)
                     for r, t in before.items()):
            return
        for c in api.connections().get("connections") or []:
            chains = c.get("chains") or []
            if (e := old.entry_of(chains)) is None:
                continue
            actual = DIRECT if chains[0] == layout.DIRECT else e.target if isinstance(e.target, int) else None
            if mode == ALL:
                want = new.route_of(c.get("metadata") or {}).target
            elif (want := after.get(e.rule_id, actual)) != BLOCK and mode == KEEP:
                continue
            if want != actual:
                api.disconnect(c["id"])

    def _fill(self, s: Slot, old: Entry | None, new: Entry, api: _Api | None) -> None:
        """Промежуточный шаг — прежние условия с новым выходом или новые с прежним — мимо прокси не ведёт:
        на direct сначала условия, через прокси — сначала выход; блокировка ставится до снятия условий."""
        if new.target == BLOCK:
            self._select(api, s, new)
            self._files.write(block_tag(s), new.rules)
            self._write_allow(s, [])
            return
        if old and old.target != BLOCK and new.target == DIRECT:
            self._write_allow(s, new.rules)
            self._select(api, s, new)
        else:
            self._select(api, s, new)
            self._write_allow(s, new.rules)
        self._files.write(block_tag(s), [])

    def _write(self, s: Slot, e: Entry | None) -> None:
        self._files.write(block_tag(s), e.rules if e and e.target == BLOCK else [])
        self._write_allow(s, e.rules if e and e.target != BLOCK else [])

    def _write_allow(self, s: Slot, rules: list[dict]) -> None:
        if s != OTHERS:  # у «Все остальные» вместо rule-set — final
            self._files.write(allow_tag(s), rules)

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


def _files(e: Entry | None) -> tuple[list[dict], bool] | None:
    """Что слот e пишет в файлы rule-set: условия и блокирует ли."""
    return (e.rules, e.target == BLOCK) if e else None
