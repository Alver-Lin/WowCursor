import ctypes as C
from ctypes import wintypes as W
import threading

from ..input import Screen
from .keys import WIN, WIN_NAMES


_user = C.WinDLL("user32", use_last_error=True)
_kernel = C.WinDLL("kernel32", use_last_error=True)
_ulong_ptr = C.c_size_t
_hook_proc = C.WINFUNCTYPE(C.c_ssize_t, C.c_int, C.c_size_t, C.c_ssize_t)
_MARKER = 0x574F5743
_CAPTURE = 0x8001


class MouseHook(C.Structure):
    _fields_ = [("point", W.POINT), ("data", W.DWORD), ("flags", W.DWORD),
                ("time", W.DWORD), ("extra", _ulong_ptr)]


class KeyHook(C.Structure):
    _fields_ = [("vk", W.DWORD), ("scan", W.DWORD), ("flags", W.DWORD),
                ("time", W.DWORD), ("extra", _ulong_ptr)]


class MouseInput(C.Structure):
    _fields_ = [("dx", W.LONG), ("dy", W.LONG), ("data", W.DWORD),
                ("flags", W.DWORD), ("time", W.DWORD), ("extra", _ulong_ptr)]


class KeyInput(C.Structure):
    _fields_ = [("vk", W.WORD), ("scan", W.WORD), ("flags", W.DWORD),
                ("time", W.DWORD), ("extra", _ulong_ptr)]


class InputData(C.Union):
    _fields_ = [("mouse", MouseInput), ("key", KeyInput)]


class Input(C.Structure):
    _fields_ = [("type", W.DWORD), ("data", InputData)]


_user.SetWindowsHookExW.argtypes = [C.c_int, _hook_proc, W.HINSTANCE, W.DWORD]
_user.SetWindowsHookExW.restype = W.HANDLE
_user.CallNextHookEx.argtypes = [W.HANDLE, C.c_int, C.c_size_t, C.c_ssize_t]
_user.CallNextHookEx.restype = C.c_ssize_t
_user.UnhookWindowsHookEx.argtypes = [W.HANDLE]
_user.SendInput.argtypes = [W.UINT, C.POINTER(Input), C.c_int]
_user.SendInput.restype = W.UINT
_user.SetThreadDpiAwarenessContext.argtypes = [W.HANDLE]
_user.SetThreadDpiAwarenessContext.restype = W.HANDLE
_kernel.GetModuleHandleW.argtypes = [W.LPCWSTR]
_kernel.GetModuleHandleW.restype = W.HMODULE

_MOUSE_BUTTONS = {
    0x0201: (0, True), 0x0202: (0, False),
    0x0204: (1, True), 0x0205: (1, False),
    0x0207: (2, True), 0x0208: (2, False),
}
_MOUSE_FLAGS = [(0x02, 0x04), (0x08, 0x10), (0x20, 0x40), (0x80, 0x100), (0x80, 0x100)]


class WindowsDevice:
    name = "Windows"

    def __init__(self):
        self._thread = None
        self._thread_id = 0
        self._capture_request = None
        self._anchor = None
        self._hidden = False

    def screen(self):
        _user.SetThreadDpiAwarenessContext(W.HANDLE(-4))  # Per-monitor aware V2
        return Screen(0, 0, _user.GetSystemMetrics(0), _user.GetSystemMetrics(1))

    def require_permission(self, capture=False):
        return None

    def start(self, router, fail):
        ready = threading.Event()
        errors = []

        @_hook_proc
        def mouse(code, message, data):
            try:
                if code >= 0:
                    info = C.cast(data, C.POINTER(MouseHook)).contents
                    if not info.flags & 1:
                        if message == 0x0200:
                            x, y = info.point.x, info.point.y
                            ax, ay = self._anchor or (x, y)
                            if router.motion(x, y, x - ax, y - ay):
                                return 1
                        if message in _MOUSE_BUTTONS:
                            button, down = _MOUSE_BUTTONS[message]
                            if router.change("button", button, down):
                                return 1
                        if message in (0x020B, 0x020C):
                            button = 2 + ((info.data >> 16) & 0xFFFF)
                            if router.change("button", button, message == 0x020B):
                                return 1
                        if message in (0x020A, 0x020E):
                            value = C.c_short(info.data >> 16).value
                            if router.scroll(value if message == 0x020E else 0,
                                             value if message == 0x020A else 0):
                                return 1
            except Exception:
                fail()
            return _user.CallNextHookEx(None, code, message, data)

        @_hook_proc
        def keyboard(code, message, data):
            try:
                if code >= 0:
                    info = C.cast(data, C.POINTER(KeyHook)).contents
                    if not info.flags & 0x10:
                        scan = info.scan | (0x100 if info.flags & 1 else 0)
                        key = WIN_NAMES.get(scan)
                        if key and router.change("key", key, not bool(info.flags & 0x80)):
                            return 1
            except Exception:
                fail()
            return _user.CallNextHookEx(None, code, message, data)

        def run():
            _user.SetThreadDpiAwarenessContext(W.HANDLE(-4))
            self._thread_id = _kernel.GetCurrentThreadId()
            packet = W.MSG()
            _user.PeekMessageW(C.byref(packet), None, 0, 0, 0)
            module = _kernel.GetModuleHandleW(None)
            mouse_hook = _user.SetWindowsHookExW(14, mouse, module, 0)
            key_hook = _user.SetWindowsHookExW(13, keyboard, module, 0)
            if not mouse_hook or not key_hook:
                errors.append(C.WinError(C.get_last_error()))
            ready.set()
            try:
                if not errors:
                    while _user.GetMessageW(C.byref(packet), None, 0, 0) > 0:
                        if packet.message == _CAPTURE and self._capture_request:
                            self._set_capture(*self._capture_request)
                        _user.TranslateMessage(C.byref(packet))
                        _user.DispatchMessageW(C.byref(packet))
            finally:
                if mouse_hook:
                    _user.UnhookWindowsHookEx(mouse_hook)
                if key_hook:
                    _user.UnhookWindowsHookEx(key_hook)
                if self._hidden:
                    _user.ShowCursor(True)
                    self._hidden = False
                self._thread_id = 0

        self._thread = threading.Thread(target=run, name="win32-input", daemon=True)
        self._thread.start()
        if not ready.wait(3):
            raise RuntimeError("启动 Win32 输入钩子超时。")
        if errors:
            raise errors[0]

    def stop(self):
        if self._thread_id:
            _user.PostThreadMessageW(self._thread_id, 0x0012, 0, 0)
        if self._thread:
            self._thread.join(timeout=1)
            self._thread = None

    def capture(self, active, x, y):
        if _kernel.GetCurrentThreadId() == self._thread_id:
            self._set_capture(active, x, y)
        elif self._thread_id:
            self._capture_request = (active, x, y)
            _user.PostThreadMessageW(self._thread_id, _CAPTURE, 0, 0)

    def _set_capture(self, active, x, y):
        self._anchor = (x, y) if active else None
        _user.SetCursorPos(x, y)
        if active != self._hidden:
            _user.ShowCursor(not active)
            self._hidden = active

    @staticmethod
    def _send(packet):
        if _user.SendInput(1, C.byref(packet), C.sizeof(Input)) != 1:
            raise RuntimeError("Windows 拒绝输入注入。请确认目标应用和 WowCursor 使用相同权限等级。")

    @classmethod
    def _mouse(cls, flags, x=0, y=0, data=0):
        cls._send(Input(0, InputData(mouse=MouseInput(x, y, data, flags, 0, _MARKER))))

    def move(self, x, y):
        left, top, width, height = (_user.GetSystemMetrics(n) for n in (76, 77, 78, 79))
        nx = round((x - left) * 65535 / max(1, width - 1))
        ny = round((y - top) * 65535 / max(1, height - 1))
        self._mouse(0xC001, nx, ny)

    def button(self, button, down):
        if 0 <= button < len(_MOUSE_FLAGS):
            flags = _MOUSE_FLAGS[button][0 if down else 1]
            self._mouse(flags, data=max(0, button - 2))

    def key(self, key, down, repeat):
        code = WIN.get(key)
        if code is not None:
            flags = 0x08 | (0x01 if code & 0x100 else 0) | (0 if down else 0x02)
            self._send(Input(1, InputData(key=KeyInput(0, code & 0xFF, flags, 0, _MARKER))))

    def scroll(self, x, y):
        if x:
            self._mouse(0x1000, data=x)
        if y:
            self._mouse(0x0800, data=y)
