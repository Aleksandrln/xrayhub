"""Раскладка конфига sing-box: слоты правил, их rule-set и selector — часть конфига, которую правка правил не меняет.

У слота i два rule-set (файлы, rulesets.RuleSetFiles) и selector:
  {rule_set: slot-i-block, action: reject}   — условия, если правило блокирует;
  {rule_set: slot-i, outbound: sel-<gen>-i}  — иначе; selector выбирает direct или xr-<gen>-i.
xr-<gen>-i — VLESS на 127.0.0.1:upstream_port с пользователем slot-i (хаб xray, UUID — loopback.user_id). «Все остальные» — slot-others-block
и final sel-<gen>-others.
"""
from __future__ import annotations

from dataclasses import dataclass

DIRECT = "direct"  # outbound direct
OTHERS = "others"  # слот «Все остальные»
RULES_DIR = "rules"  # каталог файлов rule-set рядом с конфигом sing-box
KNOWN = "known"  # rule-set известных программ: остальным вместо «Все остальные» — отказ (Settings.block_unknown)
REFUSE = "refuse"  # outbound VLESS в хаб xray с loopback.REFUSE_USER: отказ UDP, сеанс держится (config._refuse)
REVIVE = "revive-udp"  # rule-set: UDP «Блокировать» — в REFUSE (Settings.revive_udp); пусто — reject

type Slot = int | str  # номер слота или OTHERS


def allow_tag(slot: Slot) -> str:
    return f"slot-{slot}"


def block_tag(slot: Slot) -> str:
    return f"slot-{slot}-block"


def slot_user(slot: Slot) -> str:
    """Пользователь хаба xray слота."""
    return f"slot-{slot}"


@dataclass(frozen=True)
class Layout:
    """gen — в тегах selector: выбор, сохранённый sing-box в cache.db при прежней раскладке, к новым тегам
    не подходит, и selector начинает с default — xr. upstream_port, upstream_secret — хаб xray: порт и секрет UUID
    пользователей."""
    slots: int
    gen: str
    upstream_port: int
    upstream_secret: str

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

    def slot_of(self, chains: list[str]) -> Slot | None:
        """Слот соединения по тегам chains Clash API (selector слота); None — не слот этой раскладки."""
        prefix = self.sel("")
        for tag in chains:
            if tag.startswith(prefix):
                key = tag.removeprefix(prefix)
                return int(key) if key.isdigit() else key
        return None
