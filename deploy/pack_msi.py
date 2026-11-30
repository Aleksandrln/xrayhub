"""MSI для культур параллельно (run_build_msi.bat): python pack_msi.py <версия> <культура>...

Сборка — dist\\XrayHub (run_build.bat). Для каждой культуры: страница лицензии dist\\License-<культура>.rtf
(license_rtf.py), затем wix build со своим промежуточным каталогом build\\wix-<культура> — процессы wix не делят файлы.
Вывод wix печатается по культурам после завершения. Код выхода 1 — хотя бы один MSI не собран."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import license_rtf

_HERE = Path(__file__).resolve().parent
_DIST = _HERE / "dist"


def _msi(version: str, culture: str) -> Path:
    return _DIST / f"XrayHub-{version}-{culture}.msi"


def _command(version: str, culture: str) -> list[str]:
    return ["wix", "build", "-arch", "x64", "-ext", "WixToolset.UI.wixext",
            "-culture", culture, "-loc", str(_HERE / "config" / f"{culture}.wxl"),
            "-d", f"Version={version}", "-d", f"Culture={culture}", "-d", f"App={_DIST / 'XrayHub'}",
            "-d", f"Root={_HERE.parent}", "-d", f"License={_DIST / f'License-{culture}.rtf'}",
            "-intermediateFolder", str(_HERE / "build" / f"wix-{culture}"),
            "-o", str(_msi(version, culture)), str(_HERE / "config" / "xrayhub.wxs")]


def main() -> int:
    if len(sys.argv) < 3:
        print("python pack_msi.py <версия> <культура>...")
        return 2
    version, cultures = sys.argv[1], sys.argv[2:]
    for culture in cultures:
        license_rtf.write(culture, _DIST / f"License-{culture}.rtf")
    print(f"Упаковка (WiX, параллельно): {', '.join(_msi(version, c).name for c in cultures)}...")
    procs = {c: subprocess.Popen(_command(version, c), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 encoding="utf-8", errors="replace") for c in cultures}
    failed = []
    for culture, proc in procs.items():
        out = proc.communicate()[0].strip()
        if out:
            print(f"\n[{culture}]\n{out}")
        if proc.returncode:
            failed.append(culture)
    if failed:
        print(f"\nНе собраны: {', '.join(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
