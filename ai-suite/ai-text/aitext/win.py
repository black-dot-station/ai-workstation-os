"""Win32 through ctypes: global hotkeys, the clipboard and synthetic key presses.

Plain copy and paste don't need the clipboard history service (cbdhsvc) that the
custom build turns off: they go through user32 directly.
"""

from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
VK_CONTROL, VK_SHIFT, VK_MENU, VK_LWIN, VK_RWIN = 0x11, 0x10, 0x12, 0x5B, 0x5C

ULONG_PTR = ctypes.c_size_t


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


user32.OpenClipboard.argtypes = [wintypes.HWND]
user32.OpenClipboard.restype = wintypes.BOOL
user32.CloseClipboard.restype = wintypes.BOOL
user32.EmptyClipboard.restype = wintypes.BOOL
user32.GetClipboardData.argtypes = [wintypes.UINT]
user32.GetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
user32.SetClipboardData.restype = wintypes.HANDLE
user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetForegroundWindow.restype = wintypes.HWND
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalLock.restype = wintypes.LPVOID
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
kernel32.GetCurrentThreadId.restype = wintypes.DWORD
user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
user32.RegisterClipboardFormatW.restype = wintypes.UINT
user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                ctypes.POINTER(wintypes.DWORD)]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]


def _open_clipboard(tries: int = 20) -> None:
    for _ in range(tries):  # another app may hold it for a moment
        if user32.OpenClipboard(None):
            return
        time.sleep(0.025)
    raise RuntimeError("The clipboard is in use by another program.")


def get_clipboard_text() -> str | None:
    _open_clipboard()
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            return None
        try:
            return ctypes.wstring_at(pointer)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def set_clipboard_text(text: str) -> None:
    data = ctypes.create_unicode_buffer(text)
    size = ctypes.sizeof(data)
    handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, size)
    if not handle:
        raise MemoryError("GlobalAlloc failed")
    pointer = kernel32.GlobalLock(handle)
    ctypes.memmove(pointer, data, size)
    kernel32.GlobalUnlock(handle)
    _open_clipboard()
    try:
        user32.EmptyClipboard()
        if not user32.SetClipboardData(CF_UNICODETEXT, handle):
            kernel32.GlobalFree(handle)
            raise RuntimeError("SetClipboardData failed")
        # The clipboard owns the memory now.
    finally:
        user32.CloseClipboard()


def clipboard_sequence() -> int:
    return int(user32.GetClipboardSequenceNumber())


def _key(vk: int, up: bool) -> INPUT:
    item = INPUT(type=INPUT_KEYBOARD)
    item.u.ki = KEYBDINPUT(wVk=vk, wScan=0, dwFlags=KEYEVENTF_KEYUP if up else 0, time=0, dwExtraInfo=0)
    return item


def send_ctrl(letter: str) -> None:
    vk = ord(letter.upper())
    keys = (INPUT * 4)(_key(VK_CONTROL, False), _key(vk, False), _key(vk, True), _key(VK_CONTROL, True))
    user32.SendInput(4, keys, ctypes.sizeof(INPUT))


def wait_modifiers_released(timeout: float = 1.5) -> None:
    """The hotkey's own Ctrl/Alt are still down; a Ctrl+C sent now would become Ctrl+Alt+C."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if not any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in (VK_CONTROL, VK_SHIFT, VK_MENU, VK_LWIN, VK_RWIN)):
            return
        time.sleep(0.02)


def copy_selection(timeout: float = 0.8) -> str | None:
    """Copy the selection in the foreground app; None when nothing was copied."""
    wait_modifiers_released()
    before = clipboard_sequence()
    send_ctrl("c")
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if clipboard_sequence() != before:
            time.sleep(0.03)
            return get_clipboard_text()
        time.sleep(0.02)
    return None


def paste_into(hwnd, text: str, restore: str | None) -> None:
    """Paste text into the window that had the selection, then put the old clipboard back."""
    set_clipboard_text(text)
    if hwnd:
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.12)
    wait_modifiers_released()
    send_ctrl("v")
    if restore is not None:
        time.sleep(0.4)  # let the target app read the clipboard first
        set_clipboard_text(restore)


def foreground_window():
    return user32.GetForegroundWindow()


_VK_NAMES = {"space": 0x20, "enter": 0x0D, "tab": 0x09, "insert": 0x2D, "pause": 0x13}


def parse_hotkey(spec: str) -> tuple[int, int]:
    """'ctrl+alt+p' -> (modifiers, virtual key)."""
    mods, vk = MOD_NOREPEAT, None
    for part in spec.lower().replace(" ", "").split("+"):
        if part in ("ctrl", "control"):
            mods |= MOD_CONTROL
        elif part == "alt":
            mods |= MOD_ALT
        elif part == "shift":
            mods |= MOD_SHIFT
        elif part == "win":
            mods |= MOD_WIN
        elif len(part) == 1 and part.isalnum():
            vk = ord(part.upper())
        elif part.startswith("f") and part[1:].isdigit() and 1 <= int(part[1:]) <= 24:
            vk = 0x70 + int(part[1:]) - 1
        elif part in _VK_NAMES:
            vk = _VK_NAMES[part]
        else:
            raise ValueError(f"unknown key '{part}' in hotkey '{spec}'")
    if vk is None:
        raise ValueError(f"hotkey '{spec}' has no key")
    return mods, vk


def hotkey_loop(bindings: dict[int, tuple[int, int]], on_hotkey, ready=None) -> None:
    """Register hotkeys on this thread and call on_hotkey(id) for each press until WM_QUIT.

    A key another program already has is skipped, and the others still work:
    ready(thread_id, taken_ids) says which were skipped. Only when no key at all can be
    registered does this raise RuntimeError.
    """
    registered, taken = [], []
    try:
        for hotkey_id, (mods, vk) in bindings.items():
            if user32.RegisterHotKey(None, hotkey_id, mods, vk):
                registered.append(hotkey_id)
            else:
                taken.append(hotkey_id)
        if not registered:
            raise RuntimeError("Every hotkey is already used by another program.")
        if ready:
            ready(int(kernel32.GetCurrentThreadId()), taken)
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY:
                on_hotkey(int(msg.wParam))
    finally:
        for hotkey_id in registered:
            user32.UnregisterHotKey(None, hotkey_id)


def stop_hotkey_loop(thread_id: int) -> None:
    user32.PostThreadMessageW(thread_id, WM_QUIT, 0, 0)


THREAD_QUERY_LIMITED_INFORMATION = 0x0800
kernel32.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenThread.restype = wintypes.HANDLE
kernel32.GetProcessIdOfThread.argtypes = [wintypes.HANDLE]
kernel32.GetProcessIdOfThread.restype = wintypes.DWORD
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
user32.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]


def thread_in_process(thread_id: int, pid: int) -> bool:
    """Whether the thread exists and belongs to pid (thread ids are reused after a thread ends)."""
    handle = kernel32.OpenThread(THREAD_QUERY_LIMITED_INFORMATION, False, thread_id)
    if not handle:
        return False
    try:
        return kernel32.GetProcessIdOfThread(handle) == pid
    finally:
        kernel32.CloseHandle(handle)


def post_hotkey(thread_id: int, pid: int, hotkey_id: int) -> bool:
    """Act as if hotkey_id was pressed, from another process (the desktop icons).

    False when the helper isn't running. The helper may bring its window to the front:
    a real hotkey gives it that right, a posted message doesn't."""
    if not thread_in_process(thread_id, pid):
        return False
    user32.AllowSetForegroundWindow(pid)
    return bool(user32.PostThreadMessageW(thread_id, WM_HOTKEY, hotkey_id, 0))


user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
MB_ICONWARNING, MB_TOPMOST = 0x30, 0x40000


def message_box(text: str, title: str) -> None:
    user32.MessageBoxW(None, text, title, MB_ICONWARNING | MB_TOPMOST)


# Formats that password managers and other apps set to keep a copy out of clipboard
# history and cloud sync (the same ones Windows' own history honours).
_PRIVATE_FORMATS = ("ExcludeClipboardContentFromMonitorProcessing", "Clipboard Viewer Ignore")
_CAN_INCLUDE = "CanIncludeInClipboardHistory"


def clipboard_is_private() -> bool:
    for name in _PRIVATE_FORMATS:
        if user32.IsClipboardFormatAvailable(user32.RegisterClipboardFormatW(name)):
            return True
    fmt = user32.RegisterClipboardFormatW(_CAN_INCLUDE)
    if not user32.IsClipboardFormatAvailable(fmt):
        return False
    _open_clipboard()
    try:
        handle = user32.GetClipboardData(fmt)
        pointer = kernel32.GlobalLock(handle) if handle else None
        if not pointer:
            return True
        try:
            return ctypes.c_uint32.from_address(pointer).value == 0
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def foreground_app() -> str:
    """The foreground window's program, such as 'chrome.exe'; '' when unknown."""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), ctypes.byref(pid))
    handle = kernel32.OpenProcess(0x1000, False, pid.value)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(260)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return ""
        return buffer.value.rsplit("\\", 1)[-1]
    finally:
        kernel32.CloseHandle(handle)


def dpi_aware() -> None:
    """Use real pixels, so a screenshot and Tk's coordinates match on scaled displays."""
    try:
        ctypes.WinDLL("user32").SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor v2
    except (AttributeError, OSError):
        try:
            ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            pass


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


def work_area(x: int, y: int) -> tuple[int, int, int, int] | None:
    """(left, top, right, bottom) of the monitor nearest (x, y), without the taskbar."""
    user32.MonitorFromPoint.restype = wintypes.HANDLE
    user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
    monitor = user32.MonitorFromPoint(wintypes.POINT(x, y), 2)   # MONITOR_DEFAULTTONEAREST
    info = MONITORINFO()
    info.cbSize = ctypes.sizeof(MONITORINFO)
    if not monitor or not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        return None
    r = info.rcWork
    return r.left, r.top, r.right, r.bottom


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ULONG_PTR), ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
                ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]


kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]


def process_table() -> dict[int, tuple[int, str]]:
    """pid -> (parent pid, program name) for every process."""
    snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)   # TH32CS_SNAPPROCESS
    if not snapshot or snapshot == wintypes.HANDLE(-1).value:
        return {}
    table = {}
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            table[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile)
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return table
