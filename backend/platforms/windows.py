import ctypes as C
from ctypes import wintypes as W
import logging
import threading

from ..input import Screen
from .windows_clipboard import WindowsClipboard
from .keys import WIN, WIN_NAMES


_user = C.WinDLL("user32", use_last_error=True)
_kernel = C.WinDLL("kernel32", use_last_error=True)
_ulong_ptr = C.c_size_t
_hook_proc = C.WINFUNCTYPE(C.c_ssize_t, C.c_int, C.c_size_t, C.c_ssize_t)
_logger = logging.getLogger(__name__)
_MARKER = 0x574F5743
_CAPTURE = 0x8001
_PARK_CURSOR = 0x8002
_WM_MOUSEWHEEL = 0x020A
_WM_MOUSEHWHEEL = 0x020E
_SPI_GETWHEELSCROLLLINES = 0x0068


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
_user.SystemParametersInfoW.argtypes = [W.UINT, W.UINT, W.LPVOID, W.UINT]
_user.SystemParametersInfoW.restype = W.BOOL
_kernel.GetModuleHandleW.argtypes = [W.LPCWSTR]
_kernel.GetModuleHandleW.restype = W.HMODULE

_MOUSE_BUTTONS = {
    0x0201: (0, True), 0x0202: (0, False),
    0x0204: (1, True), 0x0205: (1, False),
    0x0207: (2, True), 0x0208: (2, False),
}
_MOUSE_FLAGS = [(0x02, 0x04), (0x08, 0x10), (0x20, 0x40), (0x80, 0x100), (0x80, 0x100)]
# Virtual-key codes for modifiers. Scan-only SendInput sometimes fails to update
# GetAsyncKeyState, which breaks Ctrl/⌘ chord injection on the controlled PC.
_MODIFIER_VK = {
    "ShiftLeft": 0xA0, "ShiftRight": 0xA1,
    "ControlLeft": 0xA2, "ControlRight": 0xA3,
    "AltLeft": 0xA4, "AltRight": 0xA5,
    "MetaLeft": 0x5B, "MetaRight": 0x5C,
}

class _SystemCursor:
    """Temporarily hide the desktop cursor from the input thread."""

    def __init__(self):
        self._magnification = None
        self._hidden = False
        try:
            magnification = C.WinDLL("Magnification.dll", winmode=0x00000800)  # System32
            magnification.MagInitialize.argtypes = []
            magnification.MagInitialize.restype = W.BOOL
            magnification.MagShowSystemCursor.argtypes = [W.BOOL]
            magnification.MagShowSystemCursor.restype = W.BOOL
            magnification.MagUninitialize.argtypes = []
            magnification.MagUninitialize.restype = W.BOOL
        except (OSError, AttributeError):
            _logger.warning("Windows system cursor visibility API is unavailable.", exc_info=True)
            return
        if magnification.MagInitialize():
            self._magnification = magnification
        else:
            _logger.warning("Windows system cursor visibility API failed to initialize.")

    def hide(self):
        if self._hidden:
            return True
        if self._magnification is not None:
            self._hidden = bool(self._magnification.MagShowSystemCursor(False))
            if not self._hidden:
                _logger.warning("Windows did not hide the system cursor.")
        return self._hidden

    def show(self):
        if self._hidden and self._magnification.MagShowSystemCursor(True):
            self._hidden = False
        return not self._hidden

    def close(self):
        if self._magnification is not None:
            try:
                self.show()
            finally:
                self._magnification.MagUninitialize()
                self._magnification = None
                self._hidden = False


class WindowsDevice:
    clipboard = WindowsClipboard
    name = "Windows"

    def __init__(self):
        self._thread = None
        self._thread_id = 0
        self._capture_request = None
        self._anchor = None
        self._cursor = None

    def screen(self):
        _user.SetThreadDpiAwarenessContext(W.HANDLE(-4))  # Per-monitor aware V2
        return Screen(0, 0, _user.GetSystemMetrics(0), _user.GetSystemMetrics(1))

    def require_permission(self, capture=False):
        return None

    @staticmethod
    def wheel_scroll_lines():
        lines = W.UINT()
        if _user.SystemParametersInfoW(_SPI_GETWHEELSCROLLLINES, 0, C.byref(lines), 0):
            return lines.value
        return None

    def start(self, router, fail):
        self._start_input_thread(router, fail)

    def _start_input_thread(self, router=None, fail=None):
        ready = threading.Event()
        errors = []

        @_hook_proc
        def mouse(code, message, data):
            try:
                if code >= 0:
                    info = C.cast(data, C.POINTER(MouseHook)).contents
                    if router is not None and message in (_WM_MOUSEWHEEL, _WM_MOUSEHWHEEL):
                        # Mouse software can inject wheel events. Ignore our own to avoid feedback.
                        if info.extra != _MARKER:
                            value = C.c_short(info.data >> 16).value
                            x, y = (value, 0) if message == _WM_MOUSEHWHEEL else (0, value)
                            if router.scroll(x, y):
                                return 1
                    elif not info.flags & 1:
                        if router is None:
                            self._cursor.show()
                        elif message == 0x0200:
                            if self._anchor is None:
                                self._cursor.show()
                            x, y = info.point.x, info.point.y
                            ax, ay = self._anchor or (x, y)
                            if router.motion(x, y, x - ax, y - ay):
                                return 1
                        elif message in _MOUSE_BUTTONS:
                            button, down = _MOUSE_BUTTONS[message]
                            if router.change("button", button, down):
                                return 1
                        elif message in (0x020B, 0x020C):
                            button = 2 + ((info.data >> 16) & 0xFFFF)
                            if router.change("button", button, message == 0x020B):
                                return 1
            except Exception:
                if fail:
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
                        down = not bool(info.flags & 0x80)
                        # The hook sees physical transitions even when remote control
                        # consumes them before Windows updates its local keyboard state.
                        if key and router.change("key", key, down):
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
            mouse_hook = key_hook = None
            try:
                self._cursor = _SystemCursor()
                mouse_hook = _user.SetWindowsHookExW(14, mouse, module, 0)
                if not mouse_hook:
                    raise C.WinError(C.get_last_error())
                if router is not None:
                    key_hook = _user.SetWindowsHookExW(13, keyboard, module, 0)
                    if not key_hook:
                        raise C.WinError(C.get_last_error())
            except OSError as error:
                errors.append(error)
            finally:
                ready.set()
            try:
                if errors:
                    return
                while _user.GetMessageW(C.byref(packet), None, 0, 0) > 0:
                    if packet.message == _CAPTURE and self._capture_request:
                        self._set_capture(*self._capture_request)
                    elif packet.message == _PARK_CURSOR:
                        if packet.wParam:
                            self._cursor.hide()
                        else:
                            self._cursor.show()
                    else:
                        _user.TranslateMessage(C.byref(packet))
                        _user.DispatchMessageW(C.byref(packet))
            finally:
                if mouse_hook:
                    _user.UnhookWindowsHookEx(mouse_hook)
                if key_hook:
                    _user.UnhookWindowsHookEx(key_hook)
                if self._cursor:
                    self._cursor.close()
                    self._cursor = None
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
        if active:
            self._cursor.hide()
            _user.SetCursorPos(x, y)
        else:
            _user.SetCursorPos(x, y)
            self._cursor.show()

    def park_cursor(self):
        if not self._thread_id:
            self._start_input_thread()
        if not _user.PostThreadMessageW(self._thread_id, _PARK_CURSOR, 1, 0):
            raise C.WinError(C.get_last_error())

    def restore_cursor(self):
        if self._thread_id:
            _user.PostThreadMessageW(self._thread_id, _PARK_CURSOR, 0, 0)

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
        if code is None:
            return
        scan = code & 0xFF
        extended = bool(code & 0x100)
        up = 0 if down else 0x02
        vk = _MODIFIER_VK.get(key)
        if vk is not None:
            flags = (0x01 if extended else 0) | up
            self._send(Input(1, InputData(key=KeyInput(vk, scan, flags, 0, _MARKER))))
            return
        flags = 0x08 | (0x01 if extended else 0) | up
        self._send(Input(1, InputData(key=KeyInput(0, scan, flags, 0, _MARKER))))

    def scroll(self, x, y):
        if x:
            self._mouse(0x1000, data=x)
        if y:
            self._mouse(0x0800, data=y)
