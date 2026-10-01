"""Рендерер макета на проверочном экране gui/layout/demo.py. Нужен дисплей (в песочнице — xvfb-run)."""
import tkinter as tk

import pytest

from gui.kit.theme import CARD, GREEN, MUTED, PANEL, YELLOW, px
from gui.kit.update import Updater
from gui.layout import demo


@pytest.fixture(scope="module")
def root():
    """Один Tk на модуль: картинки значков (icons) кешируются и живут, пока жив их Tk."""
    try:
        r = tk.Tk()
    except tk.TclError:
        pytest.skip("нет дисплея")
    yield r
    r.destroy()


@pytest.fixture
def u(root):
    out = Updater(root, demo.page, demo.DemoOwner())
    out.widget.pack(fill="both", expand=True)
    yield out
    out.widget.destroy()


def _widgets(w):
    for c in w.winfo_children():
        yield c
        yield from _widgets(c)


def _texts(u: Updater, cls: str) -> list[str]:
    return [w.cget("text") for w in _widgets(u.widget) if w.winfo_class() == cls]


def _buttons(u: Updater) -> list:
    return [w for w in _widgets(u.widget) if w.winfo_class() == "TButton"]


def _blocks(u: Updater) -> list:
    """Узлы двух блоков из Row под заголовком."""
    return u._root.children[1].children


def test_blocks_in_order(u):
    assert _texts(u, "Label") == ["Два блока", "Первый блок: 0", "растёт по кнопке", "Второй блок: 0",
                                  "берёт значение первого", "●", "0 / 0"]
    assert _texts(u, "TButton") == ["+1", "Взять из первого", "Сброс"]


def test_callback_refreshes(u):
    add, copy, reset = _buttons(u)
    add.invoke()
    add.invoke()
    assert _texts(u, "Label")[1::2][:2] == ["Первый блок: 2", "Второй блок: 0"]
    copy.invoke()
    assert _texts(u, "Label")[3] == "Второй блок: 2"
    reset.invoke()
    assert _texts(u, "Label")[-1] == "0 / 0"


def test_configure_only_changed(u):
    first, second = (block.children[0] for block in _blocks(u))
    calls = []
    second.widget.configure = lambda **kw: calls.append(kw)
    _buttons(u)[0].invoke()
    assert first.widget.cget("text") == "Первый блок: 1" and calls == []


def test_owner_type_checked(root):
    with pytest.raises(TypeError, match="DemoOwner"):
        Updater(root, demo.page, object())


def test_row_places_children_in_columns(u):
    row = u._root.children[1]
    cells = [(c.widget.grid_info()["row"], c.widget.grid_info()["column"]) for c in row.children]
    assert cells == [(1, 1), (1, 3)]
    col = _blocks(u)[0]
    assert [c.widget.grid_info()["row"] for c in col.children] == [1, 3, 5]


def test_fill_splits_rest(u, root):
    root.geometry("600x300")
    root.update()
    a, b = (block.widget.winfo_width() for block in _blocks(u))
    assert abs(a - b) <= 1 and a > 200


def test_gap_and_padding(u):
    view = u._root.widget
    assert [view.grid_columnconfigure(i)["minsize"] for i in (0, 2)] == [px(18), px(18)]
    assert [view.grid_rowconfigure(i)["minsize"] for i in range(7)] == [px(16), 0, px(10), 0, px(10), 0, px(18)]
    assert _blocks(u)[0].widget.master.grid_columnconfigure(2)["minsize"] == px(10)


def test_align_and_self(u):
    status = u._root.children[2]
    assert all(c.widget.grid_info()["sticky"] == "ew" for c in status.children)   # center: только по оси
    add, copy = (set(block.children[2].widget.grid_info()["sticky"]) for block in _blocks(u))
    assert (add, copy) == (set("nsw"), set("nse"))


def test_colors_inherit_and_buttons_follow_surface(u):
    block = _blocks(u)[0]
    title, note, add = block.children
    assert block.widget.cget("bg") == title.widget.cget("bg") == CARD
    assert note.widget.cget("fg") == MUTED
    assert add.widget.cget("style") == "Card.Accent.TButton"
    status = u._root.children[2]
    assert status.children[2].widget.cget("style") == "Panel.Toolbutton"


def test_style_from_data(u):
    dot = u._root.children[2].children[0].widget
    assert dot.cget("fg") == GREEN
    _buttons(u)[0].invoke()
    assert dot.cget("fg") == YELLOW


def test_button_icon(u):
    reset = _buttons(u)[-1]
    assert reset.cget("image") and str(reset.cget("compound")) == "left" and reset.cget("text") == "Сброс"
