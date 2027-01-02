"""gui/kit/ui.py и разметка: пакет обновлений, модель строк, компиляция, полнота строк моделей (дисплей не нужен)."""
import re

import pytest
import slint

from gui.kit import menu, ui
from gui.pages import connections, servers
from helpers import ROOT

_UI = ROOT / "gui" / "ui"
_APP = _UI / "app.slint"


class _Rows(ui.Rows):
    """Rows, записывающая уведомления интерфейса."""

    def __init__(self) -> None:
        super().__init__()
        self.log = []

    def notify_row_changed(self, row: int) -> None:
        self.log.append(("changed", row))

    def notify_row_added(self, row: int, count: int) -> None:
        self.log.append(("added", row, count))

    def notify_row_removed(self, row: int, count: int) -> None:
        self.log.append(("removed", row, count))


def test_batch_merges_same_calls():
    done, errors = [], []
    batch = ui.Batch(errors.append)
    batch.add(done.append, 1)
    batch.add(done.append, 2)
    batch.add(done.append, 1)
    batch.flush()
    assert done == [1, 2]
    batch.flush()
    assert done == [1, 2] and not errors


def test_batch_error_does_not_stop_others():
    done, errors = [], []
    batch = ui.Batch(errors.append)
    batch.add(lambda: 1 / 0)
    batch.add(done.append, 1)
    batch.flush()
    assert done == [1] and len(errors) == 1 and isinstance(errors[0], ZeroDivisionError)


def test_rows_notify_only_changes():
    rows = _Rows()
    rows.show([{"a": 1}, {"a": 2}])
    assert rows.log == [("added", 0, 2)]
    rows.log.clear()
    rows.show([{"a": 1}, {"a": 3}, {"a": 4}])
    assert rows.log == [("changed", 1), ("added", 2, 1)]
    rows.log.clear()
    rows.show([{"a": 1}])
    assert rows.log == [("removed", 1, 2)]
    rows.log.clear()
    rows.put(0, {"a": 1})
    assert rows.log == []
    rows.show([{"a": 1}, {"a": 2}, {"a": 3}])
    rows.log.clear()
    rows.drop(1)
    assert rows.log == [("removed", 1, 1)] and rows.items == [{"a": 1}, {"a": 3}]


def test_rows_nested_lists_become_models():
    rows = _Rows()
    rows.show([{"members": [{"x": 1}]}, [{"text": "a"}]])
    assert isinstance(rows.row_data(0)["members"], slint.ListModel)
    assert isinstance(rows.row_data(1), slint.ListModel)
    assert rows.items[0] == {"members": [{"x": 1}]}  # для сравнения хранятся как есть


def test_rows_out_of_range():
    """IndexError — для Slint «строки нет»; None стал бы её значением и аварийно завершил бы процесс."""
    rows = _Rows()
    rows.show(["a"])
    rows.show([])
    with pytest.raises(IndexError):
        rows.row_data(0)


def test_markup_compiles_once():
    module = ui.load(_APP)
    assert ui.load(_APP) is module
    assert hasattr(module, "MainWindow")


def _fields(struct: str) -> set[str]:
    """Поля структуры разметки; Python видит «-» в именах как «_»."""
    return {k.replace("-", "_") for k, _ in getattr(ui.load(_APP), struct)()}


def test_rows_have_all_struct_fields():
    """Строки разных видов (kind) в одной модели: ListView переиспользует строку, и привязка ветки прежнего вида
    по отсутствующему полю — паника Slint «binding was of the wrong type»."""
    assert set(connections._conn_row()) == _fields("ConnRow")
    assert set(servers._row()) == _fields("ServerRow")
    rows, _ = menu._build_rows([menu.Item("a", lambda: None), "-", menu.Label("b"), ("c",),
                                menu.Fold("e", lambda: None, "1", False)])
    assert all(set(r) == _fields("ListRow") for r in rows)


def _markup() -> dict[str, str]:
    """Файл разметки от gui/ui → его текст."""
    return {p.relative_to(_UI).as_posix(): p.read_text(encoding="utf-8") for p in _UI.rglob("*.slint")}


def test_inputs_only_through_wrappers():
    """Поля ввода — только в kit/inputs.slint: обёртки TextLine/TextBox/InlineLine держат Ctrl+C/V/X при кириллице.
    Исключение — скрытый TextInput буфера обмена в app.slint."""
    used = {name: re.findall(r"\b(?:LineEdit|TextEdit|TextInput)\b", text)
            for name, text in _markup().items() if name != "kit/inputs.slint"}
    assert {k: v for k, v in used.items() if v} == {"app.slint": ["TextInput"]}


def test_hints_only_through_tip():
    """Подсказку показывает только Tip (HintArea, MenuArea) в kit/hints.slint: он убирает её и после удаления
    элемента."""
    shown = {name for name, text in _markup().items() if re.search(r'\bHint\.text = (?!"";)', text)}
    assert shown == {"kit/hints.slint"}
