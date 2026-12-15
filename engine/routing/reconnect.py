"""Закрытие открытых соединений sing-box, путь которых по новому плану другой: приложение откроет их заново по новому
плану."""
from __future__ import annotations

from typing import Protocol

from engine.singbox import layout
from engine.singbox.layout import Slot
from engine.singbox.match import matches
from .plan import BLOCK, DIRECT, Entry, Plan


class _ConnApi(Protocol):
    def connections(self) -> dict: ...

    def disconnect(self, conn_id: str = "") -> None: ...


def _target_of(plan: Plan, meta: dict) -> int | str | None:
    """Цель соединения по плану: первое правило в порядке слотов, под условия которого оно подходит; None —
    условие раньше подходящего не проверить."""
    for s in plan.layout.keys:
        if (e := plan.entries.get(s)) is None:
            continue
        if (ok := matches(e.rules, meta)) is None:
            return None
        if ok:
            return e.target
    return None


class Reconnect:
    """Из потока LiveRules. Помнит цели слотов, правила которых ушли: открытые соединения слота, оставшиеся на этой
    цели («Все остальные» туда же), проверяются и при следующих переходах."""

    def __init__(self) -> None:
        self._gone: dict[Slot, int | str] = {}

    def reset(self) -> None:
        """Новая раскладка: прежних соединений в ней нет."""
        self._gone = {}

    @staticmethod
    def refused(new: Plan, api: _ConnApi, conns: list[dict] | None = None) -> None:
        """Закрыть сеансы отказа UDP (layout.REFUSE), которые по new не блокируются: следующий пакет идёт
        по правилам (снова отказ — новый сеанс). conns — уже прочитанные соединения."""
        for c in api.connections().get("connections") or [] if conns is None else conns:
            if (c.get("chains") or [""])[0] == layout.REFUSE and _target_of(new, c.get("metadata") or {}) != BLOCK:
                api.disconnect(c["id"])

    def close(self, old: Plan, new: Plan, api: _ConnApi, switched: set[int] | frozenset[int]) -> None:
        """Закрыть открытые соединения, чья цель по new другая, чем та, по которой они идут, или порт, где ядро
        сменило сервер (switched), и сеансы отказа, которые по new не блокируются (refused). Цель соединения —
        по chains: direct или порт правила его слота в old (правило ушло — по _gone). Цель по new — _target_of;
        не проверить (нет пути процесса) — правило слота, если оно не изменилось, иначе соединение закрывается."""
        conns = api.connections().get("connections") or []
        self.refused(new, api, conns)
        for c in conns:
            chains = c.get("chains") or []
            if chains[:1] == [layout.REFUSE]:
                continue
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

    def applied(self, old: dict[Slot, Entry], new: Plan) -> None:
        """Переход от правил old к new выполнен: цели ушедших правил — в _gone, занятые снова слоты — из него."""
        self._gone = {s: t for s, t in (self._gone | {s: e.target for s, e in old.items()}).items()
                      if s not in new.entries}
