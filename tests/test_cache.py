"""gui/kit/cache.py. KeyedPack нужен дисплей (в песочнице — xvfb-run), без него пропускается."""
import tkinter as tk

import pytest

from gui.kit.cache import Batch, Cache, KeyedPack, _Keyed


class _Widget:
    def __init__(self) -> None:
        self.calls = []

    def configure(self, **kw) -> None:
        self.calls.append(kw)


def test_cache_configures_only_changes():
    w, cache = _Widget(), Cache()
    assert cache.set(w, text="a", fg="red")
    assert not cache.set(w, text="a", fg="red")
    assert cache.set(w, text="b", fg="red")
    assert w.calls == [{"text": "a", "fg": "red"}, {"text": "b"}]


def test_batch_merges_same_calls():
    done, errors = [], []
    batch = Batch(lambda: errors.append(1))
    batch.add(done.append, 1)
    batch.add(done.append, 2)
    batch.add(done.append, 1)
    batch.add(lambda: 1 / 0)
    batch.add(done.append, 3)
    batch.flush()
    batch.flush()
    assert done == [1, 2, 3] and errors == [1]


class _Node:
    def __init__(self, item: str) -> None:
        self.item, self.alive = item, True

    def destroy(self) -> None:
        self.alive = False


def test_keyed_reconciles_without_layout():
    keyed = _Keyed(str, _Node, lambda n, item: None)
    a, b, c = keyed.sync("abc")
    assert [n.item for n in keyed.sync("ca", keep=["b"])] == ["c", "a"] and b.alive
    assert keyed.sync("ab", limit=1) == [a] and keyed.pending == 1 and not c.alive
    assert set(keyed.widgets) == {"a", "b"}


@pytest.fixture
def root():
    try:
        r = tk.Tk()
    except tk.TclError:
        pytest.skip("нет дисплея")
    yield r
    r.destroy()


def test_keyed_reuses_hides_and_orders(root):
    created = []

    def create(item: str) -> tk.Label:
        created.append(item)
        return tk.Label(root)

    def update(w: tk.Label, item: str) -> None:
        w.configure(text=item)

    keyed = KeyedPack(root, str, create, update, side="top")
    other = tk.Label(root)
    other.pack()

    def shown() -> list[str]:
        return [w.cget("text") for w in root.pack_slaves() if w is not other]

    keyed.sync(["a", "b", "c"])
    first = dict(keyed.widgets)
    assert shown() == ["a", "b", "c"]

    keyed.sync(["c", "a"], keep=["b"])
    assert shown() == ["c", "a"] and keyed.widgets["b"].winfo_manager() == ""

    keyed.sync(["a", "b", "d"])
    assert shown() == ["a", "b", "d"]
    assert "c" not in keyed.widgets and all(keyed.widgets[k] is first[k] for k in "ab")
    assert created == ["a", "b", "c", "d"]


def test_keyed_limit_creates_head_only(root):
    keyed = KeyedPack(root, str, lambda item: tk.Label(root, text=item), lambda w, item: None, side="top")
    keyed.sync("abcde", limit=2)
    assert list(keyed.widgets) == ["a", "b"] and keyed.pending == 3
    keyed.sync("abcde", limit=4)
    assert list(keyed.widgets) == ["a", "b", "c", "d"] and keyed.pending == 1
    keyed.sync("dabce", limit=2)  # за пределами limit — спрятан, а не удалён
    assert [w.cget("text") for w in root.pack_slaves()] == ["d", "a"] and set(keyed.widgets) == set("abcd")
