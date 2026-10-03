# Сборка exe: из корня репозитория pyinstaller deploy/xrayhub.spec → dist/XrayHub/ (см. README, «Сборка exe»).
# Ресурсы лежат в _internal/ по тем же относительным путям, что в репозитории: код находит их через __file__.
import os

ROOT = os.path.dirname(SPECPATH)

a = Analysis(
    [os.path.join(ROOT, "run.pyw")],
    pathex=[ROOT],
    datas=[(os.path.join(ROOT, src), dst) for src, dst in [
        ("assets/*", "assets"),
        ("gui/kit/texts.toml", "gui/kit"),
        ("gui/ui/*.slint", "gui/ui"),
        ("gui/ui/icons/*.svg", "gui/ui/icons"),
    ]],
    excludes=["tkinter", "unittest", "pydoc", "pytest"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    exclude_binaries=True,
    name="XrayHub",
    icon=os.path.join(ROOT, "assets", "xrayhub.ico"),
    console=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="XrayHub", upx=False)
