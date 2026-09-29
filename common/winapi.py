"""Системные функции Windows через ctypes. На других ОС — безопасные заглушки."""
from __future__ import annotations

import subprocess
import sys

IS_WINDOWS = sys.platform == "win32"
CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0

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


def dpi_aware() -> None:
    """Вызывать до создания окон. Иначе Windows растягивает окно картинкой и текст получается мыльным.
    Tk берёт DPI экрана при запуске и сам масштабирует шрифты в пунктах; смену DPI на лету не отслеживает."""
    if not IS_WINDOWS:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # PROCESS_SYSTEM_DPI_AWARE
    except (OSError, AttributeError):
        pass


def dark_title_bar(tk_window) -> None:
    if not IS_WINDOWS:
        return
    try:
        tk_window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(tk_window.winfo_id())
        value = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(value), ctypes.sizeof(value))
    except (OSError, AttributeError):
        pass


class Tray:
    """Значок в области уведомлений (Shell_NotifyIconW) со своим окном и циклом сообщений
    в отдельном потоке. on_action(str) вызывается из этого потока: "show", "start_all",
    "stop_all", "exit"."""

    _MENU = ((1, "Открыть", "show"), (2, "Запустить все порты", "start_all"),
             (3, "Остановить все порты", "stop_all"), (0, None, None), (9, "Выход", "exit"))

    def __init__(self, tooltip: str, on_action, icon_path: str | None = None) -> None:
        if not IS_WINDOWS:
            raise OSError("трей поддерживается только в Windows")
        import threading
        self._tooltip, self._on_action, self._icon_path = tooltip, on_action, icon_path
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
        actions = {cid: act for cid, _t, act in self._MENU if cid}

        def show_menu(hwnd):
            menu = u32.CreatePopupMenu()
            for cid, text, _a in self._MENU:
                u32.AppendMenuW(menu, 0x800 if not cid else 0, cid, text)  # MF_SEPARATOR / MF_STRING
            pt = w.POINT()
            u32.GetCursorPos(ctypes.byref(pt))
            u32.SetForegroundWindow(hwnd)
            # TPM_RETURNCMD | TPM_NONOTIFY | TPM_BOTTOMALIGN
            cmd = u32.TrackPopupMenu(menu, 0x0100 | 0x0080 | 0x0020, pt.x, pt.y, 0, hwnd, None)
            u32.PostMessageW(hwnd, 0, 0, 0)  # WM_NULL — иначе меню не закрывается по клику мимо
            u32.DestroyMenu(menu)
            if cmd in actions:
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
            hicon = u32.LoadImageW(None, self._icon_path, 1, 16, 16, 0x0010)  # IMAGE_ICON, LR_LOADFROMFILE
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
