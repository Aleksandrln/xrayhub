"""Переводы данных, сохранённых прежними версиями XrayHub (state.json, архив настроек), в нынешний вид — только здесь.

Перевод — функция над записью (словарём из JSON) до её from_dict; вызывают store._parse и archive.read. Временный:
в комментарии — чьи данные он переводит и в какой версии его удалить вместе с вызовами и тестом в
tests/test_upgrade.py. Новое поле со значением по умолчанию и удалённое поле перевода не требуют (models._Record)."""
from __future__ import annotations

from common.parser.models import flatten


# Удалить в 0.5. XrayHub 0.2 и раньше хранил серверы с settings.vnext и settings.servers; программа читает только
# плоский вид (parser/models), а xray новее 26.11.9 вложенный не принимает.
def upgrade_server(d: dict) -> dict:
    """Запись сервера; меняется на месте. flatten остаётся и после: его вызывает разбор подписок."""
    flatten([d["outbound"]] if d.get("outbound") else (d.get("config") or {}).get("outbounds") or [])
    return d
