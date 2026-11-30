"""Страница лицензии мастера MSI: python license_rtf.py <культура> <файл.rtf>; pack_msi.py вызывает write.

Вступление — строка LicenseNotice из config/<культура>.wxl (абзацы через пустую строку), затем LICENSE из корня.
Строки абзацев LICENSE склеиваются: в узком окне мастера жёсткие переносы по 72 символа рвали бы строки дважды."""
from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_WXL = "{http://wixtoolset.org/schemas/v4/wxl}"


def _escape(text: str) -> str:
    out = []
    for ch in text:
        if ch in "\\{}":
            out.append("\\" + ch)
        elif ord(ch) < 128:
            out.append(ch)
        else:
            code = ord(ch)
            out.append(f"\\u{code if code < 32768 else code - 65536}?")
    return "".join(out)


def _paragraphs(text: str) -> list[str]:
    return [" ".join(line.strip() for line in block.splitlines())
            for block in re.split(r"\n\s*\n", text.strip()) if block.strip()]


def notice(culture: str) -> str:
    root = ET.parse(_HERE / "config" / f"{culture}.wxl").getroot()
    return next(s.get("Value", "") for s in root.iter(f"{_WXL}String") if s.get("Id") == "LicenseNotice")


def _heading(text: str) -> bool:
    """Заголовок GPL — короткий абзац: «0. Definitions.» или без точки в конце («Preamble»)."""
    return len(text) < 70 and (re.fullmatch(r"\d+\. .+", text) is not None or not text.endswith("."))


def rtf(notice_text: str, license_text: str) -> str:
    paras = [f"\\pard\\sa160\\b0 {_escape(p)}\\par" for p in _paragraphs(notice_text)]
    for text in _paragraphs(license_text):
        paras.append(f"\\pard\\sa120{'\\b' if _heading(text) else '\\b0'} {_escape(text)}\\par")
    return "{\\rtf1\\ansi\\deff0\\uc1{\\fonttbl{\\f0\\fswiss Segoe UI;}}\\f0\\fs17\n" + "\n".join(paras) + "\n}\n"


def write(culture: str, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(rtf(notice(culture), (_HERE.parent / "LICENSE").read_text("utf-8")), "ascii")


def main() -> int:
    if len(sys.argv) != 3:
        print("python license_rtf.py <культура> <файл.rtf>")
        return 2
    write(sys.argv[1], Path(sys.argv[2]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
