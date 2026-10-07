"""Системные функции Windows через ctypes. На других ОС — безопасные заглушки."""
from __future__ import annotations

import ipaddress
import os
import subprocess
import sys
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"
CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0
# Таблицы сокетов с PID владельца: (net, AF, TableClass, размер строки, смещения адреса, порта и PID в строке).
# TCP_TABLE_OWNER_PID_ALL = 5, UDP_TABLE_OWNER_PID = 1; MIB_TCPROW_OWNER_PID, MIB_TCP6ROW_OWNER_PID, MIB_UDP*.
_SOCKET_TABLES = (("tcp", 2, 5, 24, 4, 8, 20), ("tcp", 23, 5, 56, 0, 20, 52),
                  ("udp", 2, 1, 12, 0, 4, 8), ("udp", 23, 1, 28, 0, 20, 24))

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.CreateJobObjectW.restype = wintypes.HANDLE
    _k32.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
    _k32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
    _k32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    _k32.CreateMutexW.restype = wintypes.HANDLE
    _k32.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    _k32.CloseHandle.argtypes = (wintypes.HANDLE,)

    class _PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", wintypes.WCHAR * 260)]

    _INVALID_HANDLE = wintypes.HANDLE(-1).value
    _k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _k32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    _k32.Process32FirstW.argtypes = (wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W))
    _k32.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W))
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _k32.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                ctypes.POINTER(wintypes.DWORD))
    _shell32 = ctypes.WinDLL("shell32")
    _shell32.ShellExecuteW.restype = ctypes.c_ssize_t  # HINSTANCE: > 32 — успех
    _shell32.ShellExecuteW.argtypes = (wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                       wintypes.LPCWSTR, ctypes.c_int)

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class _BASIC_LIMIT(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD)]

    class _EXTENDED_LIMIT(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _BASIC_LIMIT), ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
    _JobObjectExtendedLimitInformation = 9

    _u32 = ctypes.WinDLL("user32", use_last_error=True)
    _WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _u32.EnumWindows.argtypes = (_WNDENUMPROC, wintypes.LPARAM)
    _u32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    _u32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _u32.IsWindowVisible.argtypes = (wintypes.HWND,)
    _u32.IsIconic.argtypes = (wintypes.HWND,)
    _u32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
    _u32.SetForegroundWindow.argtypes = (wintypes.HWND,)
    _u32.MessageBoxW.argtypes = (wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT)
    _dwmapi = ctypes.WinDLL("dwmapi")
    _dwmapi.DwmSetWindowAttribute.argtypes = (wintypes.HWND, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD)

    class _OPENFILENAMEW(ctypes.Structure):
        _fields_ = [
            ("lStructSize", wintypes.DWORD), ("hwndOwner", wintypes.HWND), ("hInstance", wintypes.HINSTANCE),
            ("lpstrFilter", wintypes.LPCWSTR), ("lpstrCustomFilter", wintypes.LPWSTR),
            ("nMaxCustFilter", wintypes.DWORD), ("nFilterIndex", wintypes.DWORD), ("lpstrFile", wintypes.LPWSTR),
            ("nMaxFile", wintypes.DWORD), ("lpstrFileTitle", wintypes.LPWSTR), ("nMaxFileTitle", wintypes.DWORD),
            ("lpstrInitialDir", wintypes.LPCWSTR), ("lpstrTitle", wintypes.LPCWSTR), ("Flags", wintypes.DWORD),
            ("nFileOffset", wintypes.WORD), ("nFileExtension", wintypes.WORD), ("lpstrDefExt", wintypes.LPCWSTR),
            ("lCustData", wintypes.LPARAM), ("lpfnHook", wintypes.LPVOID), ("lpTemplateName", wintypes.LPCWSTR),
            ("pvReserved", wintypes.LPVOID), ("dwReserved", wintypes.DWORD), ("FlagsEx", wintypes.DWORD)]

    _comdlg32 = ctypes.WinDLL("comdlg32")
    _comdlg32.GetOpenFileNameW.argtypes = (ctypes.POINTER(_OPENFILENAMEW),)
    _comdlg32.GetOpenFileNameW.restype = wintypes.BOOL

    _version = ctypes.WinDLL("version")
    _version.GetFileVersionInfoSizeW.restype = wintypes.DWORD
    _version.GetFileVersionInfoSizeW.argtypes = (wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD))
    _version.GetFileVersionInfoW.restype = wintypes.BOOL
    _version.GetFileVersionInfoW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID)
    _version.VerQueryValueW.restype = wintypes.BOOL
    _version.VerQueryValueW.argtypes = (wintypes.LPCVOID, wintypes.LPCWSTR, ctypes.POINTER(wintypes.LPVOID),
                                        ctypes.POINTER(wintypes.UINT))

    class _ICONINFO(ctypes.Structure):
        _fields_ = [("fIcon", wintypes.BOOL), ("xHotspot", wintypes.DWORD), ("yHotspot", wintypes.DWORD),
                    ("hbmMask", wintypes.HBITMAP), ("hbmColor", wintypes.HBITMAP)]

    class _BITMAP(ctypes.Structure):
        _fields_ = [("bmType", wintypes.LONG), ("bmWidth", wintypes.LONG), ("bmHeight", wintypes.LONG),
                    ("bmWidthBytes", wintypes.LONG), ("bmPlanes", wintypes.WORD), ("bmBitsPixel", wintypes.WORD),
                    ("bmBits", wintypes.LPVOID)]

    class _BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                    ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                    ("biClrImportant", wintypes.DWORD)]

    _shell32.ExtractIconExW.restype = wintypes.UINT
    _shell32.ExtractIconExW.argtypes = (wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.HICON),
                                        ctypes.POINTER(wintypes.HICON), wintypes.UINT)
    _u32.GetIconInfo.restype = wintypes.BOOL
    _u32.GetIconInfo.argtypes = (wintypes.HICON, ctypes.POINTER(_ICONINFO))
    _u32.DestroyIcon.argtypes = (wintypes.HICON,)
    _u32.GetDC.restype = wintypes.HDC
    _u32.GetDC.argtypes = (wintypes.HWND,)
    _u32.ReleaseDC.argtypes = (wintypes.HWND, wintypes.HDC)
    _gdi32 = ctypes.WinDLL("gdi32")
    _gdi32.GetObjectW.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID)
    _gdi32.GetDIBits.argtypes = (wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, wintypes.LPVOID,
                                 ctypes.POINTER(_BITMAPINFOHEADER), wintypes.UINT)
    _gdi32.DeleteObject.argtypes = (wintypes.HGDIOBJ,)

    _iphlp = ctypes.WinDLL("iphlpapi")
    for _fn in (_iphlp.GetExtendedTcpTable, _iphlp.GetExtendedUdpTable):
        _fn.restype = wintypes.DWORD
        _fn.argtypes = (wintypes.LPVOID, ctypes.POINTER(wintypes.DWORD), wintypes.BOOL, wintypes.ULONG,
                        ctypes.c_int, wintypes.ULONG)
    _ntdll = ctypes.WinDLL("ntdll")
    _ntdll.NtQueryInformationProcess.restype = ctypes.c_long
    _ntdll.NtQueryInformationProcess.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.ULONG,
                                                 ctypes.POINTER(wintypes.ULONG))

    class _UNICODE_STRING(ctypes.Structure):
        _fields_ = [("Length", wintypes.USHORT), ("MaximumLength", wintypes.USHORT), ("Buffer", ctypes.c_void_p)]

_job_handle = None


def bind_to_lifetime(proc: subprocess.Popen) -> bool:
    """Помещает процесс в Job Object с KILL_ON_JOB_CLOSE: ОС убьёт его, когда закроется
    последний дескриптор job, то есть при любом завершении приложения, включая аварийное."""
    global _job_handle
    if not IS_WINDOWS:
        return False
    if _job_handle is None:
        h = _k32.CreateJobObjectW(None, None)
        info = _EXTENDED_LIMIT()
        info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not h or not _k32.SetInformationJobObject(
                h, _JobObjectExtendedLimitInformation, ctypes.byref(info), ctypes.sizeof(info)):
            return False
        _job_handle = h
    return bool(_k32.AssignProcessToJobObject(_job_handle, int(proc._handle)))  # noqa: SLF001


_mutex = None


def acquire_single_instance(name: str) -> bool:
    """False — приложение уже запущено."""
    global _mutex
    if not IS_WINDOWS:
        return True
    _mutex = _k32.CreateMutexW(None, False, f"Local\\{name}")
    return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS


def set_app_id(app_id: str) -> None:
    """Свой AppUserModelID: при запуске из python панель задач показывает значок окна, а не python."""
    if IS_WINDOWS:
        _shell32.SetCurrentProcessExplicitAppUserModelID.argtypes = (wintypes.LPCWSTR,)
        _shell32.SetCurrentProcessExplicitAppUserModelID(app_id)


def is_admin() -> bool:
    if not IS_WINDOWS:
        return os.geteuid() == 0
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (OSError, AttributeError):
        return False


def run_as_admin(exe: str, args: list[str]) -> bool:
    """Запустить программу с правами администратора (запрос UAC), без окна. False — пользователь
    отказал или не Windows. Процесс не привязывается к Job Object: чужой токен не позволяет."""
    if not IS_WINDOWS:
        return False
    params = subprocess.list2cmdline(args)
    return _shell32.ShellExecuteW(None, "runas", exe, params, os.getcwd(), 0) > 32  # SW_HIDE


def processes() -> list[tuple[str, str]]:
    """Запущенные процессы: (имя exe, полный путь). Путь пустой, если к процессу нет доступа."""
    if not IS_WINDOWS:
        return _proc_linux()
    out = []
    snap = _k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if snap in (None, _INVALID_HANDLE):
        return out
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        ok = _k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            out.append((entry.szExeFile, _process_path(entry.th32ProcessID)))
            ok = _k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        _k32.CloseHandle(snap)
    return out


def _process_path(pid: int) -> str:
    h = _k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        return buf.value if _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) else ""
    finally:
        _k32.CloseHandle(h)


def _proc_linux() -> list[tuple[str, str]]:
    out = []
    for d in Path("/proc").glob("[0-9]*"):
        try:
            path = os.readlink(d / "exe")
        except OSError:
            path = ""
        try:
            name = Path(path).name if path else (d / "comm").read_text().strip()
        except OSError:
            continue
        out.append((name, path))
    return out


def socket_owners() -> dict[tuple[str, str, int], int]:
    """Локальные сокеты TCP и UDP → PID: (tcp|udp, адрес, порт) → pid; адрес "" — сокет на всех адресах.
    Не Windows — пусто."""
    out: dict[tuple[str, str, int], int] = {}
    if not IS_WINDOWS:
        return out
    for net, af, table, row, addr_at, port_at, pid_at in _SOCKET_TABLES:
        fn = _iphlp.GetExtendedTcpTable if net == "tcp" else _iphlp.GetExtendedUdpTable
        size = wintypes.DWORD(0)
        fn(None, ctypes.byref(size), False, af, table, 0)
        for _ in range(3):  # таблица могла вырасти между запросами размера и данных
            buf = ctypes.create_string_buffer(size.value + 4096)
            size.value = len(buf)
            err = fn(buf, ctypes.byref(size), False, af, table, 0)
            if err != 122:  # ERROR_INSUFFICIENT_BUFFER
                break
        if err:
            continue
        data = buf.raw
        for i in range(int.from_bytes(data[:4], "little")):
            base = 4 + i * row
            raw = data[base + addr_at:base + addr_at + (4 if af == 2 else 16)]
            addr = "" if not any(raw) else str(ipaddress.ip_address(raw))
            port = int.from_bytes(data[base + port_at:base + port_at + 2], "big")
            out[(net, addr, port)] = int.from_bytes(data[base + pid_at:base + pid_at + 4], "little")
    return out


def command_line(pid: int) -> str:
    """Строка запуска процесса; нет доступа (процесс с правами выше) — пусто."""
    if not IS_WINDOWS:
        try:
            raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        except OSError:
            return ""
        return raw.rstrip(b"\0").replace(b"\0", b" ").decode(errors="replace")
    h = _k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        size = wintypes.ULONG(0)
        _ntdll.NtQueryInformationProcess(h, 60, None, 0, ctypes.byref(size))  # ProcessCommandLineInformation
        if not size.value:
            return ""
        buf = ctypes.create_string_buffer(size.value)
        if _ntdll.NtQueryInformationProcess(h, 60, buf, size.value, ctypes.byref(size)) != 0:
            return ""
        us = _UNICODE_STRING.from_buffer(buf)  # Buffer указывает внутрь buf
        return ctypes.wstring_at(us.Buffer, us.Length // 2) if us.Buffer else ""
    finally:
        _k32.CloseHandle(h)


def exe_info(path: str) -> tuple[str, tuple[int, int, bytes] | None]:
    """Название (FileDescription из ресурсов) и значок exe: (ширина, высота, пиксели RGBA). Не прочитались или
    не Windows — "" и None."""
    if not IS_WINDOWS or not path:
        return "", None
    return _exe_description(path), _exe_icon(path)


def _exe_description(path: str) -> str:
    size = _version.GetFileVersionInfoSizeW(path, None)
    if not size:
        return ""
    data = ctypes.create_string_buffer(size)
    if not _version.GetFileVersionInfoW(path, 0, size, data):
        return ""
    ptr, n = wintypes.LPVOID(), wintypes.UINT()
    langs = []
    if _version.VerQueryValueW(data, "\\VarFileInfo\\Translation", ctypes.byref(ptr), ctypes.byref(n)) \
            and n.value >= 4:
        words = (wintypes.WORD * (n.value // 2)).from_address(ptr.value)
        langs = list(zip(words[0::2], words[1::2]))
    for lang, page in langs + [(0x0409, 0x04B0), (0x0409, 0x04E4)]:  # без таблицы языков — английский
        key = f"\\StringFileInfo\\{lang:04x}{page:04x}\\FileDescription"
        if _version.VerQueryValueW(data, key, ctypes.byref(ptr), ctypes.byref(n)) and n.value > 1 and ptr.value:
            if text := ctypes.wstring_at(ptr.value).strip():
                return text
    return ""


def _exe_icon(path: str) -> tuple[int, int, bytes] | None:
    """Первый большой значок exe (32×32 при 100 %: Slint уменьшит его чётче, чем увеличит маленький)."""
    icon = wintypes.HICON()
    if not _shell32.ExtractIconExW(path, 0, ctypes.byref(icon), None, 1) or not icon.value:
        return None
    info = _ICONINFO()
    try:
        if not _u32.GetIconInfo(icon, ctypes.byref(info)):
            return None
        color = _bitmap_bgra(info.hbmColor) if info.hbmColor else None  # нет — чёрно-белый значок
        mask = _bitmap_bgra(info.hbmMask) if color and info.hbmMask else None
    finally:
        for bitmap in (info.hbmColor, info.hbmMask):
            if bitmap:
                _gdi32.DeleteObject(bitmap)
        _u32.DestroyIcon(icon)
    if not color:
        return None
    w, h, px = color
    px = bytearray(px)
    if not any(px[3::4]) and mask and mask[:2] == (w, h):  # без альфа-канала: прозрачное — белое в маске
        px[3::4] = bytes(0 if m else 255 for m in mask[2][0::4])
    px[0::4], px[2::4] = px[2::4], px[0::4]  # BGRA → RGBA
    return w, h, bytes(px)


def _bitmap_bgra(bitmap: int) -> tuple[int, int, bytes] | None:
    """Пиксели картинки GDI: (ширина, высота, BGRA сверху вниз)."""
    bm = _BITMAP()
    if not _gdi32.GetObjectW(bitmap, ctypes.sizeof(bm), ctypes.byref(bm)) or bm.bmWidth <= 0:
        return None
    w, h = bm.bmWidth, abs(bm.bmHeight)
    head = _BITMAPINFOHEADER(biSize=ctypes.sizeof(_BITMAPINFOHEADER), biWidth=w, biHeight=-h, biPlanes=1,
                             biBitCount=32)  # biCompression 0 — BI_RGB
    buf = ctypes.create_string_buffer(w * h * 4)
    dc = _u32.GetDC(None)
    try:
        lines = _gdi32.GetDIBits(dc, bitmap, 0, h, buf, ctypes.byref(head), 0)  # DIB_RGB_COLORS
    finally:
        _u32.ReleaseDC(None, dc)
    return (w, h, buf.raw) if lines == h else None


def message_box(title: str, text: str, error: bool = False) -> None:
    """Сообщение до создания окна приложения. Не Windows — в stderr."""
    if not IS_WINDOWS:
        sys.stderr.write(f"{title}: {text}\n")
        return
    _u32.MessageBoxW(None, text, title, 0x10 if error else 0x40)  # MB_ICONERROR / MB_ICONINFORMATION


def pick_file(title: str, filters: list[tuple[str, str]]) -> str:
    """Диалог выбора файла; filters — (описание, маски через «;»). "" — отмена или не Windows.
    Блокирует поток до закрытия диалога: вызывать не из потока интерфейса."""
    if not IS_WINDOWS:
        return ""
    ctypes.WinDLL("ole32").CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED: диалог использует COM
    spec = ctypes.create_unicode_buffer("".join(f"{d}\0{m}\0" for d, m in filters) + "\0")
    path = ctypes.create_unicode_buffer(1024)
    ofn = _OPENFILENAMEW()
    ofn.lStructSize = ctypes.sizeof(ofn)
    ofn.lpstrFilter = ctypes.cast(spec, wintypes.LPCWSTR)
    ofn.lpstrFile = ctypes.cast(path, wintypes.LPWSTR)
    ofn.nMaxFile = len(path)
    ofn.lpstrTitle = title
    ofn.Flags = 0x1000 | 0x800 | 0x8  # OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR
    return path.value if _comdlg32.GetOpenFileNameW(ctypes.byref(ofn)) else ""


def _own_windows() -> list[int]:
    """Видимые окна верхнего уровня этого процесса (окно трея скрыто и сюда не попадает)."""
    pid, found = os.getpid(), []

    def on_window(hwnd, _param):
        owner = wintypes.DWORD()
        _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and _u32.IsWindowVisible(hwnd):
            found.append(hwnd)
        return True

    _u32.EnumWindows(_WNDENUMPROC(on_window), 0)
    return found


def style_windows(front: bool = False) -> None:
    """Тёмный заголовок у окон процесса; front — развернуть свёрнутое и вывести на передний план.
    Вызывать после показа окна: до него окна нет."""
    if not IS_WINDOWS:
        return
    dark = ctypes.c_int(1)
    for hwnd in _own_windows():
        # 20 — DWMWA_USE_IMMERSIVE_DARK_MODE
        _dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), ctypes.sizeof(dark))
        if front:
            if _u32.IsIconic(hwnd):
                _u32.ShowWindow(hwnd, 9)  # SW_RESTORE
            _u32.SetForegroundWindow(hwnd)


class Tray:
    """Значок в области уведомлений (Shell_NotifyIconW) со своим окном и циклом сообщений
    в отдельном потоке. menu() собирает пункты при каждом открытии, в потоке трея: (текст, действие),
    (текст, действие, отмечен), (текст, [пункты]) — подменю, (текст, None) — неактивный, None — разделитель;
    «\t» в тексте отделяет подпись справа. on_action(действие) вызывается из потока трея, клик по значку —
    on_action("show")."""

    def __init__(self, tooltip: str, menu, on_action, icon_path: str | None = None) -> None:
        if not IS_WINDOWS:
            raise OSError("трей поддерживается только в Windows")
        import threading
        self._tooltip, self._on_action, self._icon_path = tooltip, on_action, icon_path
        self._menu = menu
        self._ready = threading.Event()
        self._hwnd = None
        threading.Thread(target=self._run, name="tray", daemon=True).start()
        if not self._ready.wait(5) or not self._hwnd:
            raise OSError("не удалось создать значок в трее")

    def _run(self) -> None:
        import ctypes
        from ctypes import wintypes as w

        u32, sh, k32 = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("shell32"), _k32
        LRESULT = ctypes.c_ssize_t
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [("style", w.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                        ("cbWndExtra", ctypes.c_int), ("hInstance", w.HINSTANCE), ("hIcon", w.HICON),
                        ("hCursor", w.HANDLE), ("hbrBackground", w.HBRUSH), ("lpszMenuName", w.LPCWSTR),
                        ("lpszClassName", w.LPCWSTR)]

        class NOTIFYICONDATAW(ctypes.Structure):
            _fields_ = [("cbSize", w.DWORD), ("hWnd", w.HWND), ("uID", w.UINT), ("uFlags", w.UINT),
                        ("uCallbackMessage", w.UINT), ("hIcon", w.HICON), ("szTip", w.WCHAR * 128),
                        ("dwState", w.DWORD), ("dwStateMask", w.DWORD), ("szInfo", w.WCHAR * 256),
                        ("uVersion", w.UINT), ("szInfoTitle", w.WCHAR * 64), ("dwInfoFlags", w.DWORD),
                        ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", w.HICON)]

        u32.DefWindowProcW.argtypes = (w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        u32.DefWindowProcW.restype = LRESULT
        u32.CreateWindowExW.argtypes = (w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID)
        u32.CreateWindowExW.restype = w.HWND
        u32.RegisterClassW.argtypes = (ctypes.POINTER(WNDCLASSW),)
        u32.LoadImageW.argtypes = (w.HINSTANCE, w.LPCWSTR, w.UINT, ctypes.c_int, ctypes.c_int, w.UINT)
        u32.LoadImageW.restype = w.HANDLE
        u32.LoadIconW.argtypes = (w.HINSTANCE, w.LPVOID)
        u32.LoadIconW.restype = w.HICON
        u32.GetSystemMetrics.argtypes = (ctypes.c_int,)
        u32.CreatePopupMenu.restype = w.HMENU
        u32.AppendMenuW.argtypes = (w.HMENU, w.UINT, ctypes.c_size_t, w.LPCWSTR)
        u32.TrackPopupMenu.argtypes = (w.HMENU, w.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.HWND, w.LPVOID)
        u32.DestroyMenu.argtypes = (w.HMENU,)
        u32.DestroyWindow.argtypes = (w.HWND,)
        u32.SetForegroundWindow.argtypes = (w.HWND,)
        u32.PostMessageW.argtypes = (w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        u32.RegisterWindowMessageW.argtypes = (w.LPCWSTR,)
        u32.RegisterWindowMessageW.restype = w.UINT
        sh.Shell_NotifyIconW.argtypes = (w.DWORD, ctypes.POINTER(NOTIFYICONDATAW))
        k32.GetModuleHandleW.argtypes = (w.LPCWSTR,)
        k32.GetModuleHandleW.restype = w.HMODULE

        WM_APP_TRAY, WM_DESTROY, WM_CLOSE = 0x8001, 0x0002, 0x0010
        WM_LBUTTONUP, WM_LBUTTONDBLCLK, WM_RBUTTONUP, WM_CONTEXTMENU = 0x0202, 0x0203, 0x0205, 0x007B
        NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
        NIF_MESSAGE, NIF_ICON, NIF_TIP = 1, 2, 4
        taskbar_created = u32.RegisterWindowMessageW("TaskbarCreated")
        MF_GRAYED, MF_CHECKED, MF_POPUP, MF_SEPARATOR = 0x1, 0x8, 0x10, 0x800

        def build(items, actions):
            """HMENU из пунктов; действия — по номерам команд в actions. Подменю удаляются вместе с меню."""
            menu = u32.CreatePopupMenu()
            for item in items:
                if item is None:
                    u32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
                    continue
                text, action, *mark = item
                if isinstance(action, list):
                    u32.AppendMenuW(menu, MF_POPUP, build(action, actions), text)
                    continue
                cid = len(actions) + 1
                actions[cid] = action
                flags = (MF_CHECKED if mark and mark[0] else 0) | (MF_GRAYED if action is None else 0)
                u32.AppendMenuW(menu, flags, cid, text)
            return menu

        def show_menu(hwnd):
            actions = {}
            menu = build(self._menu(), actions)
            pt = w.POINT()
            u32.GetCursorPos(ctypes.byref(pt))
            u32.SetForegroundWindow(hwnd)
            # TPM_RETURNCMD | TPM_NONOTIFY | TPM_BOTTOMALIGN
            cmd = u32.TrackPopupMenu(menu, 0x0100 | 0x0080 | 0x0020, pt.x, pt.y, 0, hwnd, None)
            u32.PostMessageW(hwnd, 0, 0, 0)  # WM_NULL — иначе меню не закрывается по клику мимо
            u32.DestroyMenu(menu)
            if actions.get(cmd) is not None:
                self._on_action(actions[cmd])

        def wndproc(hwnd, msg, wparam, lparam):
            if msg == WM_APP_TRAY:
                ev = lparam & 0xFFFF
                if ev in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    self._on_action("show")
                elif ev in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    show_menu(hwnd)
                return 0
            if msg == taskbar_created:  # Проводник перезапустился — значок нужно добавить заново
                sh.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self._nid))
                return 0
            if msg == WM_CLOSE:
                u32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                sh.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
                u32.PostQuitMessage(0)
                return 0
            return u32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc = WNDPROC(wndproc)  # ссылка обязательна: иначе GC соберёт колбэк
        hinst = k32.GetModuleHandleW(None)
        wc = WNDCLASSW(lpfnWndProc=self._wndproc, hInstance=hinst, lpszClassName="XrayHubTray")
        u32.RegisterClassW(ctypes.byref(wc))
        self._hwnd = u32.CreateWindowExW(0, "XrayHubTray", "XrayHub", 0, 0, 0, 0, 0, None, None, hinst, None)
        if not self._hwnd:
            self._ready.set()
            return

        hicon = None
        if self._icon_path:
            size = u32.GetSystemMetrics(49) or 16  # SM_CXSMICON: 16 при 100 %, больше при масштабе экрана
            hicon = u32.LoadImageW(None, self._icon_path, 1, size, size, 0x0010)  # IMAGE_ICON, LR_LOADFROMFILE
        hicon = hicon or u32.LoadIconW(None, ctypes.c_void_p(32512))  # IDI_APPLICATION

        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd, nid.uID = self._hwnd, 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage, nid.hIcon, nid.szTip = WM_APP_TRAY, hicon, self._tooltip[:127]
        self._nid, self._sh, self._u32 = nid, sh, u32
        self._NIM_MODIFY = NIM_MODIFY
        sh.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))
        self._ready.set()

        msg = w.MSG()
        while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u32.TranslateMessage(ctypes.byref(msg))
            u32.DispatchMessageW(ctypes.byref(msg))

    def set_tooltip(self, text: str) -> None:
        import ctypes
        self._nid.szTip = text[:127]
        self._sh.Shell_NotifyIconW(self._NIM_MODIFY, ctypes.byref(self._nid))

    def close(self) -> None:
        if self._hwnd:
            self._u32.PostMessageW(self._hwnd, 0x0010, 0, 0)  # WM_CLOSE
            self._hwnd = None
