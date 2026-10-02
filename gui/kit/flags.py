"""Флаги стран: assets/flags.zip — SVG 4:3 из flag-icons (MIT, лицензия внутри архива).
SVG растеризует Slint под размер элемента, поэтому флаг чёткий при любом DPI."""
from __future__ import annotations

import zipfile
from pathlib import Path

import slint

_ZIP = Path(__file__).resolve().parents[2] / "assets" / "flags.zip"
_EMPTY = b'<svg xmlns="http://www.w3.org/2000/svg" width="4" height="3"/>'
_svg: dict[str, bytes] = {}           # код страны → SVG; "" — прозрачная заглушка
_images: dict[str, slint.Image] = {}  # одна картинка на код: строки моделей сравниваются по ней (ui.Rows)


def _load() -> None:
    _svg[""] = _EMPTY
    try:
        with zipfile.ZipFile(_ZIP) as z:
            _svg.update((n.removesuffix(".svg").upper(), z.read(n)) for n in z.namelist() if n.endswith(".svg"))
    except OSError:
        pass


def flag(code: str) -> slint.Image:
    """Флаг по коду страны (BR); нет флага — прозрачная картинка тех же пропорций."""
    if not _svg:
        _load()
    code = code if code in _svg else ""
    if code not in _images:
        try:
            _images[code] = slint.Image.load_from_svg_data(_svg[code])
        except Exception:  # noqa: BLE001 — битый SVG в архиве: вместо флага заглушка
            _images[code] = flag("") if code else slint.Image.load_from_svg_data(_EMPTY)
    return _images[code]
