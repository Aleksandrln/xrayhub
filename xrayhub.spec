# Сборка exe: pyinstaller xrayhub.spec → dist/XrayHub/ (см. README, «Сборка exe»).
# Ресурсы лежат в _internal/ по тем же относительным путям, что в репозитории: код находит их через __file__.

a = Analysis(
    ["run.pyw"],
    datas=[
        ("assets/*", "assets"),
        ("gui/kit/texts.toml", "gui/kit"),
        ("gui/ui/*.slint", "gui/ui"),
        ("gui/ui/icons/*.svg", "gui/ui/icons"),
    ],
    excludes=["tkinter", "unittest", "pydoc", "pytest"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    exclude_binaries=True,
    name="XrayHub",
    icon="assets/xrayhub.ico",
    console=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="XrayHub", upx=False)
