"""Загрузка разметки Slint, модель строк с обновлением только изменённых и пакет обновлений за такт опроса."""
from __future__ import annotations

import tempfile
from datetime import timedelta
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import slint

from common.texts import T

_STYLE = "fluent-dark"
SEARCH_PAUSE = timedelta(milliseconds=250)  # поле поиска: фильтр — после паузы ввода
# Скомпилированные модули живут до выхода. Объекты Slint (здесь — прототипы структур в классах модуля)
# можно освобождать только в потоке интерфейса, а классы модуля образуют циклы ссылок: выброшенный модуль
# освободил бы сборщик циклов в том потоке, где он сработал (пинг, загрузка подписок), и pyo3 аварийно
# завершил бы процесс («PyStruct is unsendable, but sent to another thread»).
_modules: dict[Path, ModuleType] = {}


def _literal(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def _texts_slint() -> str:
    """Модуль Slint с глобалом T из текстов common.texts.T: раздел — структура, ключ — её поле
    (`T.subs.add_sub` в разметке). Начальные значения — язык на момент компиляции, смену задаёт retranslate."""
    sections = {name: vars(keys) for name, keys in vars(T).items()}
    out = [f"struct Texts_{name} {{ {', '.join(f'{k}: string' for k in keys)} }}" for name, keys in sections.items()]
    out.append("export global T {")
    for name, keys in sections.items():
        values = ", ".join(f"{k}: {_literal(v)}" for k, v in keys.items())
        out.append(f"    in-out property <Texts_{name}> {name}: {{ {values} }};")
    out.append("}")
    return "\n".join(out) + "\n"


def retranslate(component: slint.Component) -> None:
    """Глобал T компонента — тексты common.texts.T: Slint пересчитывает только привязки, читающие T."""
    glob = component.T
    for name, keys in vars(T).items():
        setattr(glob, name, vars(keys))


def load(path: Path) -> ModuleType:
    """Компиляция `path`. Глобал T (texts.slint) пишется во временный каталог, который подключается как путь
    импорта: `import { T } from "texts.slint";`; компонент должен экспортировать T (retranslate)."""
    if path not in _modules:
        with tempfile.TemporaryDirectory(prefix="xrayhub-ui-") as tmp:
            Path(tmp, "texts.slint").write_text(_texts_slint(), "utf-8")
            _modules[path] = slint.load_file(path, style=_STYLE, include_paths=[Path(tmp)])
    return _modules[path]


def _to_slint(value: object) -> object:
    """Массив Slint из Python — только модель: вложенные списки → ListModel."""
    if isinstance(value, dict):
        return {k: _to_slint(v) for k, v in value.items()}
    if isinstance(value, list):
        return slint.ListModel([_to_slint(v) for v in value])
    return value


def model(items: list) -> slint.ListModel:
    """Новая модель: Slint создаёт элементы строк заново."""
    return _to_slint(items)


class Rows(slint.Model):
    """Строки модели — dict (структура Slint), list (массив) или значение. Хранятся как есть (для сравнения),
    вложенные списки становятся моделями при выдаче строки. `show` сообщает интерфейсу только об изменённых
    строках: Slint пересчитывает привязки каждой строки, о которой ему сообщили."""

    def __init__(self) -> None:
        super().__init__()
        self.items: list = []

    def row_count(self) -> int:
        return len(self.items)

    def row_data(self, row: int) -> object:
        """За пределами модели — IndexError: Slint подставит значение по умолчанию. None он принял бы за значение
        строки, и привязка `rows[i]` аварийно завершила бы процесс («binding was of the wrong type»)."""
        return _to_slint(self.items[row])

    def show(self, items: list) -> None:
        old, self.items = self.items, items
        common = min(len(old), len(items))
        for i in range(common):
            if old[i] != items[i]:
                self.notify_row_changed(i)
        if len(old) > common:
            self.notify_row_removed(common, len(old) - common)
        elif len(items) > common:
            self.notify_row_added(common, len(items) - common)

    def put(self, row: int, item: object) -> None:
        if self.items[row] != item:
            self.items[row] = item
            self.notify_row_changed(row)

    def append(self, item: object) -> None:
        self.items.append(item)
        self.notify_row_added(len(self.items) - 1, 1)

    def drop(self, row: int) -> None:
        del self.items[row]
        self.notify_row_removed(row, 1)


class Batch:
    """Обновления интерфейса за такт: одинаковые вызовы (функция и аргументы) схлопываются, flush применяет
    их по порядку. Исключение одного не отменяет остальные — его получает on_error."""

    def __init__(self, on_error: Callable[[BaseException], None]) -> None:
        self._on_error = on_error
        self._calls: dict[tuple, None] = {}

    def add(self, func: Callable, *args: object) -> None:
        self._calls[(func, *args)] = None

    def flush(self) -> None:
        calls, self._calls = self._calls, {}
        for func, *args in calls:
            try:
                func(*args)
            except Exception as e:  # noqa: BLE001 — сбой одного обновления не останавливает остальные
                self._on_error(e)
