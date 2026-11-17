# Сборка exe: из корня репозитория pyinstaller deploy/config/xrayhub.spec → dist/XrayHub/ (см. docs/windows.md, «Сборка exe»).
# Ресурсы лежат в _internal/ по тем же относительным путям, что в репозитории: код находит их через __file__.
import os
import sys

ROOT = os.path.dirname(os.path.dirname(SPECPATH))
with open(os.path.join(SPECPATH, "version.txt"), encoding="utf-8") as f:
    VERSION = f.read().strip()   # X.Y.Z, она же версия MSI (run_build_msi.bat)


def _version_info():
    """Ресурс версии exe (Свойства → Подробно); versioninfo импортируется только в Windows."""
    if sys.platform != "win32":
        return None
    from PyInstaller.utils.win32 import versioninfo as vi
    ver = (*map(int, VERSION.split(".")), 0)
    strings = {"CompanyName": "XrayHub", "FileDescription": "XrayHub", "ProductName": "XrayHub",
               "FileVersion": VERSION, "ProductVersion": VERSION, "OriginalFilename": "XrayHub.exe"}
    return vi.VSVersionInfo(
        ffi=vi.FixedFileInfo(filevers=ver, prodvers=ver),
        kids=[vi.StringFileInfo([vi.StringTable("040904B0", [vi.StringStruct(k, v) for k, v in strings.items()])]),
              vi.VarFileInfo([vi.VarStruct("Translation", [0x0409, 1200])])],
    )


a = Analysis(
    [os.path.join(ROOT, "run.pyw")],
    pathex=[ROOT],
    datas=[(os.path.join(ROOT, src), dst) for src, dst in [
        ("assets/*", "assets"),
        ("locales/*.toml", "locales"),
        ("gui/ui/*.slint", "gui/ui"),
        ("gui/ui/icons/*.svg", "gui/ui/icons"),
        ("deploy/config/version.txt", "deploy/config"),   # версия в «О программе»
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
    version=_version_info(),
    console=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="XrayHub", upx=False)
