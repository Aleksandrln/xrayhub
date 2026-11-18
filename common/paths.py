"""Файлы программы рядом с кодом: корень репозитория, в сборке — _internal\\ (datas в deploy/config/xrayhub.spec)."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
LOCALES = ROOT / "locales"
CONFIG = ROOT / "deploy" / "config"   # version.txt, cores.toml
