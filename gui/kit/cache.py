"""Обновление виджетов только там, где что-то изменилось.

- `Cache` — последние применённые опции виджетов: `configure` получает только изменённые. Tk перерисовывает
  виджет на каждый `configure`, даже с тем же значением, поэтому частые обновления без кеша видны как мигание.
- `_Keyed` — сверка списка по ключу без раскладки: новые создаются, пропавшие удаляются, остальные живут.
  С `limit` — ленивый: элементы только у первых. Раскладку делает вызывающий; `KeyedPack` — pack для gui/pages/.
- `Batch` — вызовы за такт опроса событий: одинаковые схлопываются, выполняются одним `flush`.
"""
from __future__ import annotations

import tkinter as tk
from collections.abc import Callable, Hashable, Iterable
from dataclasses import dataclass
from typing import Protocol


class _Configurable(Protocol):
    def configure(self, **kw: object) -> object: ...


@dataclass(frozen=True)
class CanvasItem:
    """Элемент Canvas для Cache.set: configure — itemconfigure."""
    canvas: tk.Canvas
    item: int

    def configure(self, **kw: object) -> None:
        self.canvas.itemconfigure(self.item, **kw)


class Cache:
    """Один на компонент (строку, карточку): его виджеты живут не дольше него."""

    def __init__(self) -> None:
        self._last: dict[_Configurable, dict[str, object]] = {}

    def set(self, widget: _Configurable, **props: object) -> bool:
        """configure(**props) без неизменившихся опций; True — что-то применено."""
        last = self._last.setdefault(widget, {})
        changed = {k: v for k, v in props.items() if k not in last or last[k] != v}
        if changed:
            widget.configure(**changed)
            last.update(changed)
        return bool(changed)


class _Item(Protocol):
    def destroy(self) -> object: ...


class _Keyed[K: Hashable, T, W: _Item]:
    """Сверка списка по ключу, без раскладки: элемент ключа живёт, пока ключ есть в items или keep, остальные
    удаляются (destroy). Показанные — результат sync в порядке items; раскладывает и прячет остальные из widgets
    вызывающий: рендерер — в ячейках grid контейнера, страницы gui/pages/ — KeyedPack.

    key(item) → ключ; create(item) → элемент (виджет, узел рендерера), update(элемент, item) — после создания
    и при каждом sync."""

    def __init__(self, key: Callable[[T], K], create: Callable[[T], W], update: Callable[[W, T], object]) -> None:
        self._key, self._create, self._update = key, create, update
        self.widgets: dict[K, W] = {}
        self.pending = 0  # элементов после limit: для них ничего не создано

    def sync(self, items: Iterable[T], keep: Iterable[K] = (), limit: int | None = None) -> list[W]:
        """limit — только первые limit элементов: остальные не создаются (ленивый список, место под них держит
        вызывающий по pending), созданные раньше живут."""
        items = list(items)
        head = items if limit is None else items[:limit]
        self.pending = len(items) - len(head)
        shown: list[W] = []
        for item in head:
            k = self._key(item)
            if (w := self.widgets.get(k)) is None:
                w = self.widgets[k] = self._create(item)
            self._update(w, item)
            shown.append(w)
        alive = {*keep, *map(self._key, items)}
        for k in [k for k in self.widgets if k not in alive]:
            self.widgets.pop(k).destroy()
        return shown


class KeyedPack[K: Hashable, T, W: tk.Widget](_Keyed[K, T, W]):
    """_Keyed для страниц gui/pages/: виджеты в master по pack в порядке items, не показанные — pack_forget.
    Другие виджеты master не трогает, но при перестановке его виджеты встают после них."""

    def __init__(self, master: tk.Misc, key: Callable[[T], K], create: Callable[[T], W],
                 update: Callable[[W, T], object], **pack: object) -> None:
        super().__init__(key, create, update)
        self._master, self._pack = master, pack

    def sync(self, items: Iterable[T], keep: Iterable[K] = (), limit: int | None = None) -> list[W]:
        shown = super().sync(items, keep, limit)
        self._order(shown)
        return shown

    def _order(self, shown: list[W]) -> None:
        """pack только с первого расхождения: pack добавляет виджет в конец, поэтому хвост перекладывается."""
        mine = set(self.widgets.values())
        packed = [w for w in self._master.pack_slaves() if w in mine]
        i = next((i for i, (a, b) in enumerate(zip(packed, shown)) if a is not b), min(len(packed), len(shown)))
        for w in packed[i:]:
            w.pack_forget()
        for w in shown[i:]:
            w.pack(**self._pack)


class Batch:
    """Отложенные вызовы. Одинаковые (функция и аргументы) выполняются один раз, в порядке первого добавления.
    Исключение вызова не останавливает остальные: on_error() вызывается внутри except (sys.exc_info)."""

    def __init__(self, on_error: Callable[[], object]) -> None:
        self._on_error = on_error
        self._calls: dict[tuple, None] = {}

    def add(self, func: Callable[..., object], *args: Hashable) -> None:
        self._calls[(func, *args)] = None

    def flush(self) -> None:
        calls, self._calls = self._calls, {}
        for func, *args in calls:
            try:
                func(*args)
            except Exception:  # noqa: BLE001 — сбой одного обновления не отменяет остальные
                self._on_error()
