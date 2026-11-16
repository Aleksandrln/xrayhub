"""Ядра для сборки: python fetch_cores.py <каталог> (run_build.bat — dist\\XrayHub\\bin).

Архивы — из config/cores.toml со сверкой SHA-256, кэш — build/cores/ рядом со скриптом: повторная сборка не
скачивает. В <каталог>/<имя>/ — только files архива и licenses, перечень версий и исходников — THIRD-PARTY.txt."""
from __future__ import annotations

import hashlib
import shutil
import sys
import tomllib
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
_CONFIG = _HERE / "config"
_CACHE = _HERE / "build" / "cores"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _archive(name: str, core: dict, cache: Path) -> Path:
    """Архив из кэша или скачанный. ValueError — хеш не совпал, OSError — не скачался."""
    path = cache / f"{name}-{core['version']}.zip"
    if path.is_file() and _sha256(path) == core["sha256"]:
        return path
    url = core["url"].format(version=core["version"])
    print(f"{name} {core['version']}: {url}")
    cache.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    req = urllib.request.Request(url, headers={"User-Agent": "XrayHub-build"})
    with urllib.request.urlopen(req, timeout=60) as r, part.open("wb") as f:
        shutil.copyfileobj(r, f)
    if (got := _sha256(part)) != core["sha256"]:
        part.unlink()
        raise ValueError(f"{name}: SHA-256 архива {got}, в cores.toml {core['sha256']}")
    part.replace(path)
    return path


def _extract(archive: Path, files: list[str], dest: Path) -> None:
    """files — имена в любом каталоге архива: у sing-box всё лежит в sing-box-<версия>-windows-amd64/."""
    with zipfile.ZipFile(archive) as z:
        found = {PurePosixPath(i.filename).name: i for i in z.infolist() if not i.is_dir()}
        if missing := [f for f in files if f not in found]:
            raise ValueError(f"{archive.name}: нет {', '.join(missing)}")
        dest.mkdir(parents=True, exist_ok=True)
        for f in files:
            (dest / f).write_bytes(z.read(found[f]))


def fetch(cores: dict[str, dict], dest: Path, cache: Path = _CACHE) -> None:
    notice = []
    for name, core in cores.items():
        out = dest / name
        shutil.rmtree(out, ignore_errors=True)
        _extract(_archive(name, core, cache), core["files"], out)
        licenses = core.get("licenses", {})
        for lic, src in licenses.items():
            shutil.copyfile(_ROOT / src, out / lic)
        texts = [f"{name}\\{f}" for f in [*(f for f in core["files"] if f.startswith("LICENSE")), *licenses]]
        notice.append(f"{name} {core['version']}\n"
                      f"  License: {core['license']} ({', '.join(texts)})\n"
                      f"  Source: {core['source'].format(version=core['version'])}\n")
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "THIRD-PARTY.txt").write_text(
        "Unmodified upstream binaries, distributed alongside XrayHub as separate programs.\n\n" + "\n".join(notice),
        "utf-8")


def main() -> int:
    if len(sys.argv) != 2:
        print("python fetch_cores.py <каталог>")
        return 2
    cores = tomllib.loads((_CONFIG / "cores.toml").read_text("utf-8"))
    try:
        fetch(cores, Path(sys.argv[1]))
    except (OSError, ValueError) as e:
        print(f"Ядра не получены: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
