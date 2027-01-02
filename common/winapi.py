"""Системные функции Windows через ctypes, которых нет в psutil и Slint. На других ОС — безопасные заглушки.
Процессы и сокеты — common/processes.py, трей — common/wintray.py."""
from __future__ import annotations

import ctypes
import os
import struct
import subprocess
import sys
import tempfile
import uuid
from collections.abc import Callable
from ctypes import wintypes as w
from typing import TextIO

IS_WINDOWS = sys.platform == "win32"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"  # автозапуск, HKCU
_RDP_KEY = r"SYSTEM\CurrentControlSet\Control\Terminal Server\WinStations\RDP-Tcp"
_FILE_OPEN_DIALOG = uuid.UUID("dc1c5a9c-e88a-4dde-a5a1-60f82a20aef7").bytes_le    # CLSID_FileOpenDialog
_I_FILE_OPEN_DIALOG = uuid.UUID("d57c7288-d4ad-4768-be02-9d969532d960").bytes_le  # IID_IFileOpenDialog

if IS_WINDOWS:
    import msvcrt
    import winreg

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.SetStdHandle.argtypes = (w.DWORD, w.HANDLE)
    _k32.CreateJobObjectW.restype = w.HANDLE
    _k32.CreateJobObjectW.argtypes = (w.LPVOID, w.LPCWSTR)
    _k32.SetInformationJobObject.argtypes = (w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD)
    _k32.AssignProcessToJobObject.argtypes = (w.HANDLE, w.HANDLE)
    _k32.CreateMutexW.restype = w.HANDLE
    _k32.CreateMutexW.argtypes = (w.LPVOID, w.BOOL, w.LPCWSTR)
    _k32.GetUserDefaultUILanguage.restype = w.WORD
    _k32.LCIDToLocaleName.argtypes = (w.DWORD, w.LPWSTR, ctypes.c_int, w.DWORD)
    _k32.WaitForSingleObject.restype = w.DWORD
    _k32.WaitForSingleObject.argtypes = (w.HANDLE, w.DWORD)
    _k32.CloseHandle.argtypes = (w.HANDLE,)
    _k32.GetSystemDirectoryW.argtypes = (w.LPWSTR, w.UINT)
    _k32.SetConsoleTitleW.argtypes = (w.LPCWSTR,)

    class _ShellExecuteInfo(ctypes.Structure):
        """SHELLEXECUTEINFOW."""
        _fields_ = [("cbSize", w.DWORD), ("fMask", w.ULONG), ("hwnd", w.HWND), ("lpVerb", w.LPCWSTR),
                    ("lpFile", w.LPCWSTR), ("lpParameters", w.LPCWSTR), ("lpDirectory", w.LPCWSTR),
                    ("nShow", ctypes.c_int), ("hInstApp", w.HINSTANCE), ("lpIDList", w.LPVOID),
                    ("lpClass", w.LPCWSTR), ("hkeyClass", w.HKEY), ("dwHotKey", w.DWORD), ("hIcon", w.HANDLE),
                    ("hProcess", w.HANDLE)]

    _shell32 = ctypes.WinDLL("shell32")
    _shell32.ShellExecuteExW.argtypes = (ctypes.POINTER(_ShellExecuteInfo),)
    _shell32.SetCurrentProcessExplicitAppUserModelID.argtypes = (w.LPCWSTR,)
    _shell32.SHGetFolderPathW.argtypes = (w.HWND, ctypes.c_int, w.HANDLE, w.DWORD, w.LPWSTR)
    _shell32.ExtractIconExW.restype = w.UINT
    _shell32.ExtractIconExW.argtypes = (w.LPCWSTR, ctypes.c_int, ctypes.POINTER(w.HICON), ctypes.POINTER(w.HICON),
                                        w.UINT)

    _u32 = ctypes.WinDLL("user32", use_last_error=True)
    _WNDENUMPROC = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    _u32.EnumWindows.argtypes = (_WNDENUMPROC, w.LPARAM)
    _u32.GetWindowThreadProcessId.argtypes = (w.HWND, ctypes.POINTER(w.DWORD))
    _u32.IsWindow.argtypes = (w.HWND,)
    _u32.IsWindowVisible.argtypes = (w.HWND,)
    _u32.IsIconic.argtypes = (w.HWND,)
    _u32.GetForegroundWindow.restype = w.HWND
    _u32.ShowWindow.argtypes = (w.HWND, ctypes.c_int)
    _u32.SetForegroundWindow.argtypes = (w.HWND,)
    _u32.MessageBoxW.argtypes = (w.HWND, w.LPCWSTR, w.LPCWSTR, w.UINT)
    _u32.GetIconInfo.argtypes = (w.HICON, w.LPVOID)
    _u32.DestroyIcon.argtypes = (w.HICON,)
    _u32.GetDC.restype = w.HDC
    _u32.GetDC.argtypes = (w.HWND,)
    _u32.ReleaseDC.argtypes = (w.HWND, w.HDC)
    _WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    _u32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    _u32.GetWindowLongPtrW.argtypes = (w.HWND, ctypes.c_int)
    _u32.SetWindowLongPtrW.restype = ctypes.c_void_p
    _u32.SetWindowLongPtrW.argtypes = (w.HWND, ctypes.c_int, ctypes.c_void_p)
    _u32.CallWindowProcW.restype = ctypes.c_ssize_t
    _u32.CallWindowProcW.argtypes = (ctypes.c_void_p, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    _u32.GetUpdateRect.argtypes = (w.HWND, w.LPVOID, w.BOOL)
    _u32.DefWindowProcW.restype = ctypes.c_ssize_t
    _u32.DefWindowProcW.argtypes = (w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    _u32.LoadImageW.restype = w.HANDLE
    _u32.LoadImageW.argtypes = (w.HINSTANCE, w.LPCWSTR, w.UINT, ctypes.c_int, ctypes.c_int, w.UINT)
    _u32.GetSystemMetrics.argtypes = (ctypes.c_int,)
    _u32.SendMessageW.restype = ctypes.c_ssize_t
    _u32.SendMessageW.argtypes = (w.HWND, w.UINT, w.WPARAM, w.LPARAM)

    _gdi32 = ctypes.WinDLL("gdi32")
    _gdi32.GetDIBits.argtypes = (w.HDC, w.HBITMAP, w.UINT, w.UINT, w.LPVOID, w.LPVOID, w.UINT)
    _gdi32.DeleteObject.argtypes = (w.HGDIOBJ,)
    _dwmapi = ctypes.WinDLL("dwmapi")
    _dwmapi.DwmSetWindowAttribute.argtypes = (w.HWND, w.DWORD, w.LPVOID, w.DWORD)

    _version = ctypes.WinDLL("version")
    _version.GetFileVersionInfoSizeW.argtypes = (w.LPCWSTR, w.LPVOID)
    _version.GetFileVersionInfoW.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID)
    _version.VerQueryValueW.argtypes = (w.LPCVOID, w.LPCWSTR, ctypes.POINTER(w.LPVOID), ctypes.POINTER(w.UINT))

    class _ExtendedLimit(ctypes.Structure):
        """JOBOBJECT_EXTENDED_LIMIT_INFORMATION; из полей нужен только LimitFlags."""
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", w.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", w.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", w.DWORD), ("SchedulingClass", w.DWORD),
                    ("IoInfo", ctypes.c_ulonglong * 6), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    class _IconInfo(ctypes.Structure):
        _fields_ = [("fIcon", w.BOOL), ("xHotspot", w.DWORD), ("yHotspot", w.DWORD), ("hbmMask", w.HBITMAP),
                    ("hbmColor", w.HBITMAP)]

    class _OpenFileName(ctypes.Structure):
        _fields_ = [
            ("lStructSize", w.DWORD), ("hwndOwner", w.HWND), ("hInstance", w.HINSTANCE), ("lpstrFilter", w.LPCWSTR),
            ("lpstrCustomFilter", w.LPWSTR), ("nMaxCustFilter", w.DWORD), ("nFilterIndex", w.DWORD),
            ("lpstrFile", w.LPWSTR), ("nMaxFile", w.DWORD), ("lpstrFileTitle", w.LPWSTR), ("nMaxFileTitle", w.DWORD),
            ("lpstrInitialDir", w.LPCWSTR), ("lpstrTitle", w.LPCWSTR), ("Flags", w.DWORD), ("nFileOffset", w.WORD),
            ("nFileExtension", w.WORD), ("lpstrDefExt", w.LPCWSTR), ("lCustData", w.LPARAM), ("lpfnHook", w.LPVOID),
            ("lpTemplateName", w.LPCWSTR), ("pvReserved", w.LPVOID), ("dwReserved", w.DWORD), ("FlagsEx", w.DWORD)]

    _ole32 = ctypes.WinDLL("ole32")
    _ole32.CoInitializeEx.argtypes = (w.LPVOID, w.DWORD)
    # GUID — указателем на его 16 байт
    _ole32.CoCreateInstance.argtypes = (ctypes.c_char_p, w.LPVOID, w.DWORD, ctypes.c_char_p,
                                        ctypes.POINTER(ctypes.c_void_p))
    _ole32.CoTaskMemFree.argtypes = (w.LPVOID,)
    _comdlg32 = ctypes.WinDLL("comdlg32")
    _comdlg32.GetOpenFileNameW.argtypes = (ctypes.POINTER(_OpenFileName),)
    _comdlg32.GetSaveFileNameW.argtypes = (ctypes.POINTER(_OpenFileName),)

_job = None
_mutex = None
_app_windows: list[int] = []  # окна процесса, видимые при последнем style_windows
_paint_procs: dict[int, int] = {}  # окно → его прежняя оконная процедура (on_paint_request)
_paint_hook = None                 # оконная процедура on_paint_request: ctypes держит её, пока живы окна
_on_paint = None
_window_handles: dict[str, tuple[int, int]] = {}  # .ico → (маленький, большой): загружаются один раз


def bind_to_lifetime(proc: subprocess.Popen) -> bool:
    """Помещает процесс в Job Object с KILL_ON_JOB_CLOSE: ОС убьёт его, когда закроется
    последний дескриптор job, то есть при любом завершении приложения, включая аварийное."""
    global _job
    if not IS_WINDOWS:
        return False
    if _job is None:
        h = _k32.CreateJobObjectW(None, None)
        info = _ExtendedLimit(LimitFlags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        # 9 — JobObjectExtendedLimitInformation
        if not h or not _k32.SetInformationJobObject(h, 9, ctypes.byref(info), ctypes.sizeof(info)):
            return False
        _job = h
    return bool(_k32.AssignProcessToJobObject(_job, int(proc._handle)))  # noqa: SLF001


def acquire_single_instance(name: str) -> bool:
    """False — приложение уже запущено."""
    global _mutex
    if not IS_WINDOWS:
        return True
    _mutex = _k32.CreateMutexW(None, False, f"Local\\{name}")
    # ERROR_ALREADY_EXISTS; ERROR_ACCESS_DENIED — mutex держит программа с правами администратора, а у этой их нет
    return ctypes.get_last_error() not in (183, 5)


def redirect_std(fd: int) -> None:
    """Стандартные вывод и ошибки Win32 → файл дескриптора fd. Нативный код (паника Rust в Slint) пишет в них,
    а не в дескрипторы CRT; у pythonw их нет."""
    if IS_WINDOWS:
        handle = msvcrt.get_osfhandle(fd)
        for std in (0xFFFFFFF5, 0xFFFFFFF4):  # STD_OUTPUT_HANDLE, STD_ERROR_HANDLE
            _k32.SetStdHandle(std, handle)


def set_app_id(app_id: str) -> None:
    """Свой AppUserModelID: при запуске из python панель задач показывает значок окна, а не python."""
    if IS_WINDOWS:
        _shell32.SetCurrentProcessExplicitAppUserModelID(app_id)


def ui_language() -> str:
    """Язык интерфейса Windows ('ru-RU'); на других ОС — ''."""
    if not IS_WINDOWS:
        return ""
    buf = ctypes.create_unicode_buffer(85)  # LOCALE_NAME_MAX_LENGTH
    # LANGID — это LCID с порядком сортировки по умолчанию
    return buf.value if _k32.LCIDToLocaleName(_k32.GetUserDefaultUILanguage(), buf, len(buf), 0) else ""


def is_admin() -> bool:
    return bool(_shell32.IsUserAnAdmin()) if IS_WINDOWS else os.geteuid() == 0


def run_as_admin(exe: str, args: list[str]) -> int:
    """Запустить программу с правами администратора (запрос UAC), без окна. Дескриптор процесса (wait_process);
    0 — пользователь отказал или не Windows. Процесс не привязывается к Job Object: чужой токен не позволяет."""
    if not IS_WINDOWS:
        return 0
    info = _ShellExecuteInfo(cbSize=ctypes.sizeof(_ShellExecuteInfo), fMask=0x40,  # SEE_MASK_NOCLOSEPROCESS
                             lpVerb="runas", lpFile=exe, lpParameters=subprocess.list2cmdline(args),
                             lpDirectory=os.getcwd(), nShow=0)  # SW_HIDE
    if not _shell32.ShellExecuteExW(ctypes.byref(info)):
        return 0
    return info.hProcess or 0


def wait_process(handle: int, timeout: float) -> bool:
    """Дождаться завершения процесса по дескриптору run_as_admin и закрыть дескриптор. False — не завершился за
    timeout (с)."""
    if not (IS_WINDOWS and handle):
        return True
    try:
        return _k32.WaitForSingleObject(handle, int(timeout * 1000)) == 0  # WAIT_OBJECT_0
    finally:
        _k32.CloseHandle(handle)


def installed() -> tuple[str, str]:
    """Каталог и язык установки MSI (HKCU\\Software\\XrayHub: InstallDir, Culture); не установлена или не Windows —
    пустые."""
    if not IS_WINDOWS:
        return "", ""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\XrayHub") as key:
            return str(winreg.QueryValueEx(key, "InstallDir")[0]), str(winreg.QueryValueEx(key, "Culture")[0])
    except OSError:
        return "", ""


def run_entry(name: str) -> str:
    """Команда автозапуска name из HKCU\\...\\Run; нет или не Windows — пусто."""
    if not IS_WINDOWS:
        return ""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            return str(winreg.QueryValueEx(key, name)[0])
    except OSError:
        return ""


def set_run_entry(name: str, command: str) -> None:
    """Записать команду автозапуска name в HKCU\\...\\Run; "" — удалить. Вне Windows — ничего. OSError — не вышло."""
    if not IS_WINDOWS:
        return
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
        if command:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, command)
        else:
            try:
                winreg.DeleteValue(key, name)
            except FileNotFoundError:
                pass


def machine_guid() -> str:
    """MachineGuid Windows (HKLM\\SOFTWARE\\Microsoft\\Cryptography): задаётся при установке ОС; вне Windows или
    без ключа — пусто."""
    if not IS_WINDOWS:
        return ""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            return str(winreg.QueryValueEx(key, "MachineGuid")[0])
    except OSError:
        return ""


def rdp_port() -> int:
    """Порт, на котором Windows принимает удалённый рабочий стол; вне Windows или без ключа — 0."""
    if not IS_WINDOWS:
        return 0
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _RDP_KEY) as key:
            return int(winreg.QueryValueEx(key, "PortNumber")[0])
    except OSError:
        return 0


def system_dir() -> str:
    """C:\\Windows\\System32; вне Windows — пусто. От переменных окружения не зависит: их задаёт пользователь."""
    if not IS_WINDOWS:
        return ""
    buf = ctypes.create_unicode_buffer(w.MAX_PATH)
    _k32.GetSystemDirectoryW(buf, len(buf))
    return buf.value


def program_files() -> str:
    """C:\\Program Files: запись — только администраторам. OSError — не Windows или каталог не найден."""
    buf = ctypes.create_unicode_buffer(w.MAX_PATH)
    if not IS_WINDOWS or _shell32.SHGetFolderPathW(None, 0x26, None, 0, buf):   # CSIDL_PROGRAM_FILES
        raise OSError("Program Files")
    return buf.value


def install_msi(path: str, log: str) -> int:
    """Установить MSI и дождаться конца; код выхода msiexec. Прогресс — без «Отмена» и без итогового окна."""
    return subprocess.run(f'"{system_dir()}\\msiexec.exe" /i "{path}" /qb-! /norestart /l*v "{log}"',
                          check=False).returncode


def open_console(title: str) -> TextIO:
    """Окно консоли у процесса без неё; поток вывода в окно."""
    _k32.AllocConsole()
    _k32.SetConsoleTitleW(title)
    return open("CONOUT$", "w", encoding="utf-8")


def console_key() -> str:
    """Клавиша, нажатая в окне консоли; '' — нет."""
    return msvcrt.getwch() if msvcrt.kbhit() else ""


def start_detached(command: str, cwd: str = "") -> None:
    """Процесс, который переживёт приложение: без консоли, вне Job Object (bind_to_lifetime), рабочий каталог — cwd,
    по умолчанию %TEMP% (не держит каталог программы); вне Windows — ничего. command — строка запуска как есть
    (для cmd /c). OSError — не запустился."""
    if IS_WINDOWS:
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        subprocess.Popen(command, cwd=cwd or tempfile.gettempdir(), creationflags=flags, close_fds=True)


def open_file(path: str) -> None:
    """Открыть файл или URL программой по умолчанию; вне Windows — ничего. OSError — не открылся."""
    if IS_WINDOWS:
        os.startfile(path)


def show_file(path: str) -> None:
    """Проводник с выделенным файлом; вне Windows — ничего."""
    if IS_WINDOWS:
        subprocess.Popen(f'explorer /select,"{path}"')


def _exe_description(path: str) -> str:
    size = _version.GetFileVersionInfoSizeW(path, None)
    data = ctypes.create_string_buffer(size)
    if not size or not _version.GetFileVersionInfoW(path, 0, size, data):
        return ""
    ptr, n = w.LPVOID(), w.UINT()
    langs = []
    if _version.VerQueryValueW(data, "\\VarFileInfo\\Translation", ctypes.byref(ptr), ctypes.byref(n)):
        raw = ctypes.string_at(ptr.value, n.value)
        langs = list(struct.iter_unpack("<HH", raw[:len(raw) // 4 * 4]))
    for lang, page in langs + [(0x0409, 0x04B0), (0x0409, 0x04E4)]:  # без таблицы языков — английский
        key = f"\\StringFileInfo\\{lang:04x}{page:04x}\\FileDescription"
        if _version.VerQueryValueW(data, key, ctypes.byref(ptr), ctypes.byref(n)) and n.value > 1:
            if text := ctypes.wstring_at(ptr.value).strip():
                return text
    return ""


def _bitmap_bgra(bitmap: int) -> tuple[int, int, bytes] | None:
    """Пиксели картинки GDI: (ширина, высота, BGRA сверху вниз). Первый GetDIBits без буфера заполняет размер
    в BITMAPINFOHEADER, второй — пиксели в 32 бита (biHeight < 0 — строки сверху вниз)."""
    head = ctypes.create_string_buffer(struct.pack("<I", 40), 40 + 3 * 4)  # + маски цветов BI_BITFIELDS
    dc = _u32.GetDC(None)
    try:
        if not _gdi32.GetDIBits(dc, bitmap, 0, 0, None, head, 0):  # 0 — DIB_RGB_COLORS
            return None
        wd, ht = struct.unpack_from("<ii", head, 4)
        ht = abs(ht)
        struct.pack_into("<iiHHII", head, 4, wd, -ht, 1, 32, 0, 0)  # BI_RGB, biSizeImage
        buf = ctypes.create_string_buffer(wd * ht * 4)
        lines = _gdi32.GetDIBits(dc, bitmap, 0, ht, buf, head, 0)
    finally:
        _u32.ReleaseDC(None, dc)
    return (wd, ht, buf.raw) if wd > 0 and lines == ht else None


def _exe_icon(path: str) -> tuple[int, int, bytes] | None:
    """Первый большой значок exe (32×32 при 100 %: Slint уменьшит его чётче, чем увеличит маленький). Значок без
    альфа-канала (старый формат с маской) — None: вместо него буква."""
    icon = w.HICON()
    if not _shell32.ExtractIconExW(path, 0, ctypes.byref(icon), None, 1) or not icon.value:
        return None
    info = _IconInfo()
    try:
        if not _u32.GetIconInfo(icon, ctypes.byref(info)) or not info.hbmColor:
            return None
        pixels = _bitmap_bgra(info.hbmColor)
    finally:
        for bitmap in (info.hbmColor, info.hbmMask):
            if bitmap:
                _gdi32.DeleteObject(bitmap)
        _u32.DestroyIcon(icon)
    if not pixels or not any(pixels[2][3::4]):
        return None
    wd, ht, px = pixels
    px = bytearray(px)
    px[0::4], px[2::4] = px[2::4], px[0::4]  # BGRA → RGBA
    return wd, ht, bytes(px)


def exe_info(path: str) -> tuple[str, tuple[int, int, bytes] | None]:
    """Название (FileDescription из ресурсов) и значок exe: (ширина, высота, пиксели RGBA). Не прочитались или
    не Windows — "" и None."""
    if not IS_WINDOWS or not path:
        return "", None
    return _exe_description(path), _exe_icon(path)


def message_box(title: str, text: str, error: bool = False) -> None:
    """Сообщение до создания окна приложения. Не Windows — в stderr."""
    if not IS_WINDOWS:
        sys.stderr.write(f"{title}: {text}\n")
        return
    _u32.MessageBoxW(None, text, title, 0x10 if error else 0x40)  # MB_ICONERROR / MB_ICONINFORMATION


def pick_file(title: str, filters: list[tuple[str, str]], save_as: str = "") -> str:
    """Диалог выбора файла; filters — (описание, маски через «;»); save_as — путь по умолчанию, диалог сохранения
    (расширение — от save_as, существующий файл — с вопросом о замене). "" — отмена или не Windows.
    Блокирует поток до закрытия диалога: вызывать не из потока интерфейса."""
    if not IS_WINDOWS:
        return ""
    _ole32.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED: диалог использует COM
    spec = ctypes.create_unicode_buffer("".join(f"{d}\0{m}\0" for d, m in filters) + "\0")
    path = ctypes.create_unicode_buffer(save_as, 1024)
    ext = os.path.splitext(save_as)[1].lstrip(".") or None
    ofn = _OpenFileName(lStructSize=ctypes.sizeof(_OpenFileName), lpstrFilter=ctypes.cast(spec, w.LPCWSTR),
                        lpstrFile=ctypes.cast(path, w.LPWSTR), nMaxFile=len(path), lpstrTitle=title,
                        lpstrDefExt=ext,
                        # OFN_OVERWRITEPROMPT | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR; открытие — и OFN_FILEMUSTEXIST
                        Flags=0x2 | 0x800 | 0x8 if save_as else 0x1000 | 0x800 | 0x8)
    dialog = _comdlg32.GetSaveFileNameW if save_as else _comdlg32.GetOpenFileNameW
    return path.value if dialog(ctypes.byref(ofn)) else ""


def _com_call(obj: ctypes.c_void_p, index: int, types: tuple = (), *args: object) -> int:
    """Метод COM-объекта по номеру в таблице; types — типы аргументов. HRESULT, меньше нуля — ошибка или отмена."""
    table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *types)(table[index])(obj, *args)


def pick_folder(title: str) -> str:
    """Диалог выбора папки (IFileOpenDialog: в GetOpenFileName папку не выбрать). "" — отмена или не Windows.
    Блокирует поток до закрытия диалога: вызывать не из потока интерфейса."""
    if not IS_WINDOWS:
        return ""
    _ole32.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED: диалог использует COM
    dialog, item, name, options = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p(), w.DWORD()
    if _ole32.CoCreateInstance(_FILE_OPEN_DIALOG, None, 1, _I_FILE_OPEN_DIALOG, ctypes.byref(dialog)) < 0:
        return ""
    pointer = ctypes.POINTER(ctypes.c_void_p)
    try:
        _com_call(dialog, 10, (ctypes.POINTER(w.DWORD),), ctypes.byref(options))      # GetOptions
        # SetOptions: FOS_PICKFOLDERS | FOS_FORCEFILESYSTEM | FOS_NOCHANGEDIR
        _com_call(dialog, 9, (w.DWORD,), options.value | 0x20 | 0x40 | 0x8)
        _com_call(dialog, 17, (w.LPCWSTR,), title)                                    # SetTitle
        if _com_call(dialog, 3, (w.HWND,), None) < 0:                                 # Show
            return ""
        if _com_call(dialog, 20, (pointer,), ctypes.byref(item)) < 0:                 # GetResult
            return ""
        try:
            # IShellItem.GetDisplayName(SIGDN_FILESYSPATH)
            if _com_call(item, 5, (w.DWORD, pointer), 0x80058000, ctypes.byref(name)) < 0:
                return ""
            path = ctypes.wstring_at(name)
            _ole32.CoTaskMemFree(name)
            return path
        finally:
            _com_call(item, 2)                                                        # Release
    finally:
        _com_call(dialog, 2)


def _own_windows() -> list[int]:
    """Видимые окна верхнего уровня этого процесса, кроме уведомления (common/winpopup.py); окно трея скрыто и сюда
    не попадает."""
    pid, found = os.getpid(), []

    def on_window(hwnd, _param):
        owner = w.DWORD()
        _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        # -20 — GWL_EXSTYLE, 0x80 — WS_EX_TOOLWINDOW
        if owner.value == pid and _u32.IsWindowVisible(hwnd) and not _u32.GetWindowLongPtrW(hwnd, -20) & 0x80:
            found.append(hwnd)
        return True

    _u32.EnumWindows(_WNDENUMPROC(on_window), 0)
    return found


def minimized() -> bool:
    """Окна процесса (запомненные style_windows) свёрнуты или скрыты; не Windows или окон ещё нет — False."""
    return IS_WINDOWS and bool(_app_windows) and all(
        _u32.IsIconic(h) or not _u32.IsWindowVisible(h) for h in _app_windows)


def in_front() -> bool:
    """Окно, с которым работает пользователь, — этого процесса; не Windows — True. Скрытое окно
    трея, которому Windows передаёт ввод на время меню, не в счёт."""
    if not IS_WINDOWS:
        return True
    owner = w.DWORD()
    front = _u32.GetForegroundWindow()
    _u32.GetWindowThreadProcessId(front, ctypes.byref(owner))
    return owner.value == os.getpid() and bool(_u32.IsWindowVisible(front))


def _paint_wndproc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
    # 0x000F — WM_PAINT; 0x0082 — WM_NCDESTROY
    if msg == 0x000F and _on_paint and _u32.GetUpdateRect(hwnd, None, False):
        try:
            _on_paint()
        except Exception:  # noqa: BLE001 — сообщение должно дойти до прежней процедуры
            pass
    prev = _paint_procs.pop(hwnd, None) if msg == 0x0082 else _paint_procs.get(hwnd)
    if not prev:
        return _u32.DefWindowProcW(hwnd, msg, wparam, lparam)
    return _u32.CallWindowProcW(prev, hwnd, msg, wparam, lparam)


def on_paint_request(callback: Callable[[], None]) -> None:
    """callback() — Windows просит перерисовать часть окна процесса (запомненного style_windows): окно развёрнуто,
    показано, открылось из-под другого. Вызов — в главном потоке, в оконной процедуре до отрисовки по этому запросу.
    Перерисовка по запросу самой программы — без области обновления, callback не вызывается."""
    global _paint_hook, _on_paint
    if not IS_WINDOWS:
        return
    _on_paint = callback
    _paint_hook = _paint_hook or _WNDPROC(_paint_wndproc)
    for hwnd in _app_windows:
        if hwnd not in _paint_procs and _u32.IsWindow(hwnd):
            # -4 — GWLP_WNDPROC
            if prev := _u32.SetWindowLongPtrW(hwnd, -4, ctypes.cast(_paint_hook, ctypes.c_void_p)):
                _paint_procs[hwnd] = prev


def _window_icons(path: str) -> tuple[int, int]:
    """Значки из .ico: маленький (SM_CXSMICON — заголовок) и большой (SM_CXICON — Alt+Tab), под масштаб экрана."""
    if path not in _window_handles:
        # 49 — SM_CXSMICON, 11 — SM_CXICON; 1 — IMAGE_ICON, 0x0010 — LR_LOADFROMFILE
        _window_handles[path] = tuple(_u32.LoadImageW(None, path, 1, size, size, 0x0010) or 0
                             for size in (_u32.GetSystemMetrics(49), _u32.GetSystemMetrics(11)))
    return _window_handles[path]


def style_windows(front: bool = False, icon: str = "") -> None:
    """Тёмный заголовок у окон процесса, icon — путь к .ico для заголовка и Alt+Tab (значок окна Slint в сборке
    PyInstaller не виден); front — показать скрытое, развернуть свёрнутое и вывести на передний план.
    Вызывать после показа окна: до него окна нет. Окно, скрытое чужой программой (Tray It!), Slint считает
    показанным, и его show ничего не делает: такое окно находится по дескриптору, запомненному, пока оно было видно."""
    global _app_windows
    if not IS_WINDOWS:
        return
    _app_windows = _own_windows() or [h for h in _app_windows if _u32.IsWindow(h)]
    dark = ctypes.c_int(1)
    for hwnd in _app_windows:
        # 20 — DWMWA_USE_IMMERSIVE_DARK_MODE
        _dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
        for kind, handle in enumerate(_window_icons(icon) if icon else ()):
            if handle:
                _u32.SendMessageW(hwnd, 0x0080, kind, handle)  # WM_SETICON: 0 — ICON_SMALL, 1 — ICON_BIG
        if front:
            if not _u32.IsWindowVisible(hwnd):
                _u32.ShowWindow(hwnd, 5)  # SW_SHOW
            if _u32.IsIconic(hwnd):
                _u32.ShowWindow(hwnd, 9)  # SW_RESTORE
            _u32.SetForegroundWindow(hwnd)
