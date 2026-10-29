"""Правила маршрутизации по приложениям в работающем sing-box — без перезапуска.

Конфиг sing-box (singconf.config) строится по раскладке Layout: N слотов по порядку правил и «Все остальные».
У слота i два rule-set с условиями правила (файлы, rulesets.RuleSetFiles) и selector:
  {rule_set: slot-i-block, action: reject}   — условия, если правило блокирует;
  {rule_set: slot-i, outbound: sel-<gen>-i}  — иначе; selector выбирает direct или xr-<gen>-i.
xr-<gen>-i — socks в хаб xray (xrayconf.hub_fragment) с пользователем slot-i, xray ведёт его в порт группы правила.
«Все остальные» — slot-others-block и final sel-<gen>-others.

Правка условий — запись файла (sing-box перечитывает сам), смена цели — Clash API (selector) и правила хаба xray
(adrules): открытые соединения остаются на прежней цели. Новая раскладка (не хватило места, другой порт хаба,
запуск sing-box после остановки) — новый конфиг, sing-box перезапускается.

Правила занимают слоты с промежутками: вставка, удаление и перенос правила затрагивают только его слоты.
При переходе сначала заполняются новые слоты, потом очищаются старые: трафик правила всегда идёт по прежнему
или по новому плану, мимо обоих не проходит.
"""
from __future__ import annotations

import ipaddress
import re
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from common import loopback
from . import xrayconf
from .rulesets import RuleSetFiles

DIRECT, BLOCK = "direct", "block"  # цели правила, кроме порта xray
OTHERS = "others"  # слот «Все остальные»
RULES_DIR = "rules"  # каталог файлов rule-set рядом с конфигом sing-box
_MATCH_ALL = {"network": ["tcp", "udp", "icmp"]}  # условие правила без условий
_MIN_SLOTS = 16
_STEP = 2  # промежуток между правилами новой раскладки: место для вставки

type Slot = int | str  # номер слота или OTHERS


@dataclass
class Route:
    """Правило sing-box. target — локальный порт xray, DIRECT или BLOCK.
    Условия — AND, значения внутри списка — OR; пустой список условием не считается."""
    target: int | str
    processes: list[str] = field(default_factory=list)  # имена exe или полные пути
    domains: list[str] = field(default_factory=list)    # суффиксы
    ip_cidr: list[str] = field(default_factory=list)
    ports: list[int | str] = field(default_factory=list)  # 443, "8000-9000"
    id: str = ""  # id правила XrayHub


def allow_tag(slot: Slot) -> str:
    return f"slot-{slot}"


def block_tag(slot: Slot) -> str:
    return f"slot-{slot}-block"


def hub_user(slot: Slot) -> str:
    return f"slot-{slot}"


@dataclass(frozen=True)
class Layout:
    """Часть конфига sing-box, которую правка правил не меняет. gen — в тегах selector: выбор, сохранённый
    sing-box в cache.db при прежней раскладке, к новым тегам не подходит, и selector начинает с default — xr
    (хаб xray: пользователь без порта уходит в block)."""
    slots: int
    gen: str
    hub_port: int
    hub_secret: str

    @property
    def keys(self) -> list[Slot]:
        return [*range(self.slots), OTHERS]

    def sel(self, slot: Slot) -> str:
        return f"sel-{self.gen}-{slot}"

    def xr(self, slot: Slot) -> str:
        return f"xr-{self.gen}-{slot}"

    def path(self, tag: str) -> str:
        """Файл rule-set относительно каталога конфига sing-box: набор файлов — свой у раскладки (RuleSetFiles)."""
        return f"{RULES_DIR}/{self.gen}/{tag}.json"


@dataclass(frozen=True)
class _Entry:
    """Правило в слоте: условия (headless rules sing-box) и цель."""
    rule_id: str
    rules: list[dict]
    target: int | str


@dataclass(frozen=True)
class Plan:
    layout: Layout
    entries: dict[Slot, _Entry]  # OTHERS — всегда

    @property
    def users(self) -> dict[str, int]:
        """Пользователь хаба → порт xray: слоты, которые идут через прокси."""
        return {hub_user(s): e.target for s, e in self.entries.items() if isinstance(e.target, int)}


class _SelectorApi(Protocol):
    def select(self, selector: str, outbound: str) -> None: ...


def _process_regex(proc: str) -> str:
    """Имя exe или путь → process_path_regex. Без учёта регистра: process_name в sing-box сравнивает
    имя точно, а Windows отдаёт его как есть («Telegram.exe»)."""
    esc = re.escape(proc.strip().strip('"'))
    return f"(?i)^{esc}$" if "/" in proc or "\\" in proc else f"(?i)(^|[\\\\/]){esc}$"


def process_rule(procs: list[str]) -> dict:
    return {"process_path_regex": [_process_regex(p) for p in procs]}


def port_items(ports: list[int | str]) -> tuple[list[int], list[str]]:
    """Порты правила → (port, port_range) sing-box. Диапазон: «8000-9000», «8000:9000», «:1024», «1024:».
    ValueError — неверный порт."""
    single, ranges = [], []
    for p in ports:
        s = str(p).strip().replace("-", ":")
        if ":" not in s:
            single.append(_one_port(s))
            continue
        lo, hi = s.split(":", 1)
        a, b = _one_port(lo) if lo else None, _one_port(hi) if hi else None
        if a is None and b is None or a is not None and b is not None and a > b:
            raise ValueError(f"неверный диапазон портов: {p}")
        ranges.append(f"{'' if a is None else a}:{'' if b is None else b}")
    return single, ranges


def _one_port(s: str) -> int:
    if not s.isdigit() or not 1 <= int(s) <= 65535:
        raise ValueError(f"неверный порт: {s}")
    return int(s)


def check_cidr(values: list[str]) -> None:
    """ValueError — не IP и не подсеть."""
    for v in values:
        try:
            ipaddress.ip_network(v, strict=False)
        except ValueError as e:
            raise ValueError(f"неверный IP или подсеть: {v}") from e


def _conditions(r: Route) -> list[dict]:
    """Условия правила → headless rules. В одном правиле sing-box domain_suffix и ip_cidr объединяются через OR,
    поэтому при обоих ip_cidr уходит во вложенное правило logical and. Без условий — _MATCH_ALL."""
    main, extra = process_rule(r.processes) if r.processes else {}, []
    if r.domains:
        main["domain_suffix"] = r.domains
    if r.ip_cidr:
        if r.domains:
            extra.append({"ip_cidr": r.ip_cidr})
        else:
            main["ip_cidr"] = r.ip_cidr
    port, port_range = port_items(r.ports)
    if port:
        main["port"] = port
    if port_range:
        main["port_range"] = port_range
    if extra:
        main = {"type": "logical", "mode": "and", "rules": [main, *extra]}
    return [main or _MATCH_ALL]


def _capacity(n: int) -> int:
    size = _MIN_SLOTS
    while size < _STEP * (n + 1):
        size *= 2
    return size


def _spread(ids: list[str]) -> dict[str, int]:
    """Новая раскладка: через _STEP, первый слот свободен — для вставки в начало."""
    return {rid: _STEP * i + 1 for i, rid in enumerate(ids)}


def _kept(ids: list[str], old: dict[str, int]) -> set[str]:
    """Наибольший набор правил, чьи прежние слоты в новом порядке идут по возрастанию: они остаются на месте."""
    seq = [(old[r], r) for r in ids if r in old]
    best: list[list[str]] = []
    for i, (slot, rid) in enumerate(seq):
        prev = max((best[j] for j in range(i) if seq[j][0] < slot), key=len, default=[])
        best.append([*prev, rid])
    return set(max(best, key=len, default=[]))


def _assign(ids: list[str], old: dict[str, int], slots: int) -> dict[str, int] | None:
    """Слоты правил в порядке ids: правила из old по возможности остаются на месте, остальные — в промежутки.
    None — промежутка не хватило."""
    kept = _kept(ids, old)
    out: dict[str, int] = {}
    lo = -1
    for i, rid in enumerate(ids):
        if rid in kept:
            lo = out[rid] = old[rid]
            continue
        hi = next((old[r] for r in ids[i + 1:] if r in kept), slots)
        if hi - lo < 2:
            return None
        lo = out[rid] = min(lo + _STEP, hi - 1) if hi == slots else (lo + hi) // 2
    return out


class TunRules:
    """plan — в пуле ops (раскладка и слоты), restart/apply/select — в однопоточном пуле tun (файлы и Clash API),
    rule_of — из GUI (последний план)."""

    def __init__(self, folder: Path) -> None:
        self._files = RuleSetFiles(folder)
        self._hub_port = 0
        self._hub_secret = secrets.token_hex(16)
        self._layout: Layout | None = None
        self._slots: dict[str, int] = {}  # id правила → слот в _layout
        self.current: Plan | None = None
        self._live: Plan | None = None    # применённый (пул tun)
        self._selected: dict[Slot, str] = {}  # слот → выбранный outbound selector; нет — неизвестен

    # --- пул ops ---

    def plan(self, routes: list[Route], default: Route) -> Plan:
        """default — «Все остальные»: его цель и id, условия не учитываются. ids правил уникальны."""
        ids = [r.id for r in routes]
        slots = _assign(ids, self._slots, self._layout.slots) if self._layout else None
        if slots is None:
            self._hub_port = self._hub_port or loopback.free_port()
            self._layout = Layout(_capacity(len(ids)), secrets.token_hex(3), self._hub_port, self._hub_secret)
            slots = _spread(ids)
        self._slots = slots
        entries: dict[Slot, _Entry] = {slots[r.id]: _Entry(r.id, _conditions(r), r.target) for r in routes}
        entries[OTHERS] = _Entry(default.id, [_MATCH_ALL], default.target)
        self.current = Plan(self._layout, entries)
        return self.current

    def hub(self, plan: Plan) -> xrayconf.Fragment:
        """Хаб xray для plan: пользователи всех слотов раскладки, через прокси — в порт своей группы."""
        lay = plan.layout
        return xrayconf.hub_fragment(lay.hub_port, lay.hub_secret, [hub_user(s) for s in lay.keys], plan.users)

    def new_layout(self, hub_port: bool = False) -> None:
        """Следующий plan — новая раскладка (sing-box остановлен); hub_port — и новый порт хаба (занят)."""
        self._layout, self._slots = None, {}
        if hub_port:
            self._hub_port = 0

    # --- пул tun ---

    def restart(self, plan: Plan) -> None:
        """Перед запуском sing-box с раскладкой plan: все файлы заново, выбор selector неизвестен."""
        self._files.open(plan.layout.gen)
        for s in plan.layout.keys:
            self._write(s, plan.entries.get(s))
        self._live, self._selected = plan, {}

    def apply(self, plan: Plan, api: _SelectorApi | None) -> None:
        """От применённого плана к plan той же раскладки. api None — sing-box не работает: только файлы, selector
        выставит select при запуске. В конце — всё, что не записалось и не выбралось прежде (OSError, ClashError)."""
        old = self._live.entries if self._live else {}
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

    def select(self, api: _SelectorApi) -> None:
        """sing-box запущен: selector всех слотов — по применённому плану."""
        self._selected = {}
        for s, e in (self._live.entries.items() if self._live else ()):
            self._select(api, s, e)

    def _fill(self, s: Slot, old: _Entry | None, new: _Entry, api: _SelectorApi | None) -> None:
        """Промежуточный шаг — прежние условия с новым выходом или новые с прежним — мимо прокси не ведёт:
        на direct сначала условия, через прокси — сначала выход; блокировка ставится до снятия условий."""
        if new.target == BLOCK:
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

    def _write(self, s: Slot, e: _Entry | None) -> None:
        self._files.write(block_tag(s), e.rules if e and e.target == BLOCK else [])
        self._write_allow(s, e.rules if e and e.target != BLOCK else [])

    def _write_allow(self, s: Slot, rules: list[dict]) -> None:
        if s != OTHERS:  # у «Все остальные» вместо rule-set — final
            self._files.write(allow_tag(s), rules)

    def _select(self, api: _SelectorApi | None, s: Slot, e: _Entry) -> None:
        """У блокирующего правила selector не трогается: условий в slot-i нет."""
        if api is None or e.target == BLOCK:
            return
        lay = self._live.layout
        out = DIRECT if e.target == DIRECT else lay.xr(s)
        if self._selected.get(s) == out:
            return
        self._selected.pop(s, None)
        api.select(lay.sel(s), out)
        self._selected[s] = out

    # --- GUI ---

    def rule_of(self, chains: list[str]) -> str:
        """id правила соединения по тегам chains Clash API (selector слота); '' — соединение не правила."""
        if not (plan := self.current):
            return ""
        prefix = plan.layout.sel("")
        for tag in chains:
            if tag.startswith(prefix):
                key = tag.removeprefix(prefix)
                e = plan.entries.get(int(key) if key.isdigit() else key)
                return e.rule_id if e else ""
        return ""
