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


_VC_RUNTIME = ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll")
_MSVCP_MIN = (14, 40)   # с 14.40 (VS 17.10) std::mutex несовместим со старым msvcp140: падение при первой блокировке


def _check_vc_runtime(binaries):
    """VC++ runtime (нужен slint.pyd и python) берётся из системы машины сборки; в _internal он загружается раньше
    системного. Без него exe на Windows без VC++ Redistributable молча закрывается сразу после запуска."""
    if sys.platform != "win32":
        return
    import pefile
    found = {os.path.basename(dest).lower(): src for dest, src, _ in binaries}
    missing = [n for n in _VC_RUNTIME if n not in found]
    if missing:
        sys.exit(f"Нет {', '.join(missing)}: установите Microsoft Visual C++ Redistributable x64 "
                 "(https://aka.ms/vc14/vc_redist.x64.exe) и соберите снова.")
    pe = pefile.PE(found["msvcp140.dll"], fast_load=True)
    pe.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]])
    ms = pe.VS_FIXEDFILEINFO[0].FileVersionMS
    have = (ms >> 16, ms & 0xFFFF)
    if have < _MSVCP_MIN:
        sys.exit(f"msvcp140.dll {have[0]}.{have[1]} ({found['msvcp140.dll']}) старше "
                 f"{_MSVCP_MIN[0]}.{_MSVCP_MIN[1]}: обновите Microsoft Visual C++ Redistributable x64 "
                 "(https://aka.ms/vc14/vc_redist.x64.exe) и соберите снова.")


a = Analysis(
    [os.path.join(ROOT, "run.pyw")],
    pathex=[ROOT],
    datas=[(os.path.join(ROOT, src), dst) for src, dst in [
        ("assets/*", "assets"),
        ("locales/*.toml", "locales"),
        ("gui/ui/*.slint", "gui/ui"),
        ("gui/ui/icons/*.svg", "gui/ui/icons"),
        ("deploy/config/version.txt", "deploy/config"),   # версия в «О программе»
        ("deploy/config/cores.toml", "deploy/config"),    # проверенные версии ядер (exes._tested)
    ]],
    # setuptools и multiprocessing — runtime-хуки при каждом запуске (docs/windows.md, «Сборка exe»).
    excludes=["tkinter", "unittest", "pydoc", "pytest", "setuptools", "_distutils_hack", "pkg_resources",
              "multiprocessing"],
)
_check_vc_runtime(a.binaries)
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
