"""Файлы локальных rule-set sing-box (формат source): sing-box перечитывает изменённый файл сам, без перезапуска.

Запись атомарная (временный файл → os.replace): недописанный файл sing-box не прочтёт. Битый файл sing-box
не применяет — остаются прежние правила, ошибка в его логе.
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

_FORMAT = 3  # версия формата source: sing-box 1.11+


class RuleSetFiles:
    """Файлы rule-set в подкаталоге root/<набор>: тег → <тег>.json. У каждого запуска sing-box свой набор:
    процесс прежнего набора, пока жив, новых файлов не видит. Неизменённый файл не перезаписывается."""

    def __init__(self, root: Path) -> None:
        self._root = root
        self._folder = root
        self._written: dict[str, list[dict]] = {}

    def open(self, name: str) -> None:
        """Новый набор; прежние удаляются. Набор, открытый ещё работающим sing-box, в Windows может не удалиться —
        удалится при следующем open. OSError — каталог не создан."""
        self._folder, self._written = self._root / name, {}
        if self._root.is_dir():
            for f in self._root.iterdir():
                if f.name == name:
                    continue
                if f.is_dir():
                    shutil.rmtree(f, ignore_errors=True)
                else:
                    f.unlink(missing_ok=True)
        self._folder.mkdir(parents=True, exist_ok=True)

    def write(self, tag: str, rules: list[dict]) -> bool:
        """True — файл изменился (sing-box перечитает его). OSError — не записан."""
        if self._written.get(tag) == rules:
            return False
        tmp = self._folder / f"{tag}.tmp"
        tmp.write_text(json.dumps({"version": _FORMAT, "rules": rules}, ensure_ascii=False), "utf-8")
        os.replace(tmp, self._folder / f"{tag}.json")
        self._written[tag] = rules
        return True
