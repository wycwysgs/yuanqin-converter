"""Windows startup services, independent of Tk and the playback engine."""
import ctypes
from ctypes import wintypes as W
import hashlib
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import tempfile
import time


def configure_logging():
    """Prefer per-user storage, then temporary storage, then stderr."""
    log = logging.getLogger('yuanqin')
    log.setLevel(logging.INFO)
    if log.handlers: return None
    primary = Path(os.environ.get('LOCALAPPDATA') or Path.home()/'AppData/Local')/'YuanQinToolbox/logs'
    fallback = Path(tempfile.gettempdir())/'YuanQinToolbox/logs'
    errors = []
    for directory in dict.fromkeys((primary, fallback)):
        try:
            directory.mkdir(parents=True, exist_ok=True)
            path = directory/'原琴运行日志.txt'
            handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=2, encoding='utf-8')
        except OSError as exc:
            errors.append(str(exc))
            continue
        handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
        log.addHandler(handler)
        if errors: log.warning('主日志目录不可写，改用临时目录：%s', '; '.join(errors))
        return path
    log.addHandler(logging.StreamHandler())
    log.warning('日志文件不可写，仅输出到标准错误：%s', '; '.join(errors))
    return None


def enable_high_dpi():
    """Call before Tk(). Prefer per-monitor v2, retaining older Windows fallbacks."""
    if os.name != 'nt': return 'unavailable'
    user = ctypes.WinDLL('user32', use_last_error=True)
    try:
        api = user.SetProcessDpiAwarenessContext
        api.argtypes, api.restype = [W.HANDLE], W.BOOL
        if api(ctypes.c_void_p(-4)): return 'per-monitor-v2'
        if ctypes.get_last_error() == 5: return 'already-configured'
    except AttributeError: pass
    try:
        api = ctypes.WinDLL('shcore').SetProcessDpiAwareness
        api.argtypes, api.restype = [ctypes.c_int], ctypes.c_long
        result = api(2)
        if result == 0: return 'per-monitor'
        if result & 0xffffffff == 0x80070005: return 'already-configured'
    except (AttributeError, OSError): pass
    api = user.SetProcessDPIAware
    api.argtypes, api.restype = [], W.BOOL
    return 'system' if api() else 'unchanged'


def clamp_position(x, y, width, height, work_area):
    left, top, right, bottom = work_area
    return (min(max(x, left), max(left, right-width)),
            min(max(y, top), max(top, bottom-height)))


def window_outer_size(window):
    """Include native titlebar/borders at the window's current DPI."""
    if os.name == 'nt':
        user = ctypes.WinDLL('user32', use_last_error=True)
        user.GetParent.argtypes, user.GetParent.restype = [W.HWND], W.HWND
        user.GetWindowRect.argtypes, user.GetWindowRect.restype = [W.HWND, ctypes.POINTER(W.RECT)], W.BOOL
        rect = W.RECT()
        hwnd = user.GetParent(window.winfo_id()) or window.winfo_id()
        if user.GetWindowRect(hwnd, ctypes.byref(rect)):
            return rect.right-rect.left, rect.bottom-rect.top
    return window.winfo_width(), window.winfo_height()


def fit_window_position(x, y, width, height, fallback):
    """Keep the whole window in the nearest monitor's work area, including negative origins."""
    if os.name == 'nt':
        class MonitorInfo(ctypes.Structure):
            _fields_ = [('cbSize', W.DWORD), ('rcMonitor', W.RECT), ('rcWork', W.RECT), ('dwFlags', W.DWORD)]
        user = ctypes.WinDLL('user32', use_last_error=True)
        user.MonitorFromPoint.argtypes, user.MonitorFromPoint.restype = [W.POINT, W.DWORD], W.HANDLE
        user.GetMonitorInfoW.argtypes, user.GetMonitorInfoW.restype = [W.HANDLE, ctypes.POINTER(MonitorInfo)], W.BOOL
        info = MonitorInfo()
        info.cbSize = ctypes.sizeof(info)
        monitor = user.MonitorFromPoint(W.POINT(x, y), 2)
        if monitor and user.GetMonitorInfoW(monitor, ctypes.byref(info)):
            area = info.rcWork
            return clamp_position(x, y, width, height, (area.left, area.top, area.right, area.bottom))
    return clamp_position(x, y, width, height, fallback)


def place_window(window, x, y):
    """Place a Tk window at absolute virtual-desktop coordinates."""
    if os.name != 'nt':
        window.geometry(f'+{max(0,x)}+{max(0,y)}')
        return
    user = ctypes.WinDLL('user32', use_last_error=True)
    user.GetParent.argtypes, user.GetParent.restype = [W.HWND], W.HWND
    user.SetWindowPos.argtypes = [W.HWND, W.HWND, ctypes.c_int, ctypes.c_int,
                                 ctypes.c_int, ctypes.c_int, W.UINT]
    user.SetWindowPos.restype = W.BOOL
    hwnd = user.GetParent(window.winfo_id()) or window.winfo_id()
    if not user.SetWindowPos(hwnd, None, x, y, 0, 0, 0x0015):
        raise ctypes.WinError(ctypes.get_last_error())


class SingleInstance:
    """A per-user/session named handle; closing or crashing releases it automatically."""
    def __init__(self, name=None):
        identity = str(Path(os.environ.get('LOCALAPPDATA') or Path.home()).resolve()).casefold()
        digest = hashlib.sha256(identity.encode('utf-8')).hexdigest()[:20]
        self.name = name or 'Local\\YuanQinToolbox.'+digest
        self.handle = None
        self.wake_event = None
        self.kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        self.kernel.CreateMutexW.argtypes = [ctypes.c_void_p, W.BOOL, W.LPCWSTR]
        self.kernel.CreateMutexW.restype = W.HANDLE
        self.kernel.CloseHandle.argtypes, self.kernel.CloseHandle.restype = [W.HANDLE], W.BOOL
        self.kernel.CreateEventW.argtypes = [ctypes.c_void_p, W.BOOL, W.BOOL, W.LPCWSTR]
        self.kernel.CreateEventW.restype = W.HANDLE
        self.kernel.OpenEventW.argtypes, self.kernel.OpenEventW.restype = [W.DWORD, W.BOOL, W.LPCWSTR], W.HANDLE
        self.kernel.SetEvent.argtypes, self.kernel.SetEvent.restype = [W.HANDLE], W.BOOL
        self.kernel.WaitForSingleObject.argtypes, self.kernel.WaitForSingleObject.restype = [W.HANDLE, W.DWORD], W.DWORD

    def acquire(self):
        if self.handle is not None: raise RuntimeError('Instance handle already acquired')
        ctypes.set_last_error(0)
        handle = self.kernel.CreateMutexW(None, False, self.name)
        error = ctypes.get_last_error()
        if not handle: raise ctypes.WinError(error)
        if error == 183:
            self.kernel.CloseHandle(handle)
            return False
        self.handle = handle
        self.wake_event = self.kernel.CreateEventW(None, False, False, self.name+'.wake')
        if not self.wake_event:
            error = ctypes.get_last_error()
            self.close()
            raise ctypes.WinError(error)
        return True

    def close(self):
        if self.wake_event is not None:
            self.kernel.CloseHandle(self.wake_event)
            self.wake_event = None
        if self.handle is not None:
            self.kernel.CloseHandle(self.handle)
            self.handle = None

    def mark_window(self, window):
        window.update_idletasks()
        user = ctypes.WinDLL('user32', use_last_error=True)
        user.GetParent.argtypes, user.GetParent.restype = [W.HWND], W.HWND
        user.SetPropW.argtypes, user.SetPropW.restype = [W.HWND, W.LPCWSTR, W.HANDLE], W.BOOL
        hwnd = user.GetParent(window.winfo_id()) or window.winfo_id()
        if not user.SetPropW(hwnd, self.name, 1): raise ctypes.WinError(ctypes.get_last_error())
        # The existing Tk loop restores its own withdrawn state after a duplicate
        # launch. Native ShowWindow alone would leave Tk thinking it is withdrawn.
        def poll_wake():
            if self.wake_event is None: return
            if self.kernel.WaitForSingleObject(self.wake_event, 0) == 0:
                window.deiconify()
                window.lift()
            window.after(150, poll_wake)
        window.after(150, poll_wake)

    def activate_existing(self, timeout=3):
        event = self.kernel.OpenEventW(0x0002, False, self.name+'.wake')
        if event:
            try: self.kernel.SetEvent(event)
            finally: self.kernel.CloseHandle(event)
        user = ctypes.WinDLL('user32', use_last_error=True)
        callback_type = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
        user.EnumWindows.argtypes, user.EnumWindows.restype = [callback_type, W.LPARAM], W.BOOL
        user.GetPropW.argtypes, user.GetPropW.restype = [W.HWND, W.LPCWSTR], W.HANDLE
        user.ShowWindow.argtypes, user.ShowWindow.restype = [W.HWND, ctypes.c_int], W.BOOL
        user.SetForegroundWindow.argtypes, user.SetForegroundWindow.restype = [W.HWND], W.BOOL
        user.FlashWindow.argtypes, user.FlashWindow.restype = [W.HWND, W.BOOL], W.BOOL
        deadline = time.monotonic()+timeout
        while True:
            windows = []
            def visit(hwnd, _):
                if user.GetPropW(hwnd, self.name): windows.append(hwnd)
                return True
            user.EnumWindows(callback_type(visit), 0)
            if windows:
                user.ShowWindow(windows[0], 9)  # Restore hidden/minimized main window.
                if not user.SetForegroundWindow(windows[0]): user.FlashWindow(windows[0], True)
                return True
            if time.monotonic() >= deadline: return False
            time.sleep(.05)
