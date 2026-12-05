import ctypes
from functools import lru_cache
import threading

import Quartz as Q

from ..input import Screen
from . import InputMonitoringRequired
from .mac_clipboard import MacClipboard
from .keys import MAC, MAC_NAMES


_MARKER = 0x574F5743
_MOVES = (
    Q.kCGEventMouseMoved, Q.kCGEventLeftMouseDragged,
    Q.kCGEventRightMouseDragged, Q.kCGEventOtherMouseDragged,
)
_MOUSE_DOWN = (Q.kCGEventLeftMouseDown, Q.kCGEventRightMouseDown, Q.kCGEventOtherMouseDown)
_MOUSE_UP = (Q.kCGEventLeftMouseUp, Q.kCGEventRightMouseUp, Q.kCGEventOtherMouseUp)
_MODIFIERS = {
    "ShiftLeft": (Q.kCGEventFlagMaskShift, 0x02), "ShiftRight": (Q.kCGEventFlagMaskShift, 0x04),
    "ControlLeft": (Q.kCGEventFlagMaskControl, 0x01), "ControlRight": (Q.kCGEventFlagMaskControl, 0x2000),
    "AltLeft": (Q.kCGEventFlagMaskAlternate, 0x20), "AltRight": (Q.kCGEventFlagMaskAlternate, 0x40),
    "MetaLeft": (Q.kCGEventFlagMaskCommand, 0x08), "MetaRight": (Q.kCGEventFlagMaskCommand, 0x10),
}
# Sibling device bit for the other key in the same modifier family.
_MODIFIER_SIBLING = {
    "ShiftLeft": 0x04, "ShiftRight": 0x02,
    "ControlLeft": 0x2000, "ControlRight": 0x01,
    "AltLeft": 0x40, "AltRight": 0x20,
    "MetaLeft": 0x10, "MetaRight": 0x08,
}
_DEVICE_MOD_BITS = 0x01 | 0x02 | 0x04 | 0x08 | 0x10 | 0x20 | 0x40 | 0x2000


def modifier_is_down(key, flags):
    """Resolve press/release for FlagsChanged, even when device bits are missing."""
    mask, device_flag = _MODIFIERS[key]
    if flags & device_flag:
        return True
    if flags & _MODIFIER_SIBLING[key]:
        return False
    if flags & _DEVICE_MOD_BITS:
        return False
    return bool(flags & mask)


@lru_cache(maxsize=1)
def _accessibility_check():
    import objc

    bundle = objc.loadBundle(
        "ApplicationServices",
        bundle_path="/System/Library/Frameworks/ApplicationServices.framework",
        module_globals={},
    )
    funcs = {}
    objc.loadBundleFunctions(bundle, funcs, [("AXIsProcessTrustedWithOptions", b"B@")])
    return funcs["AXIsProcessTrustedWithOptions"]


def accessibility_trusted(prompt=False):
    try:
        check = _accessibility_check()
        if not prompt:
            return bool(check(None))
        from Foundation import NSDictionary

        options = NSDictionary.dictionaryWithObject_forKey_(True, "AXTrustedCheckOptionPrompt")
        return bool(check(options))
    except (AttributeError, OSError, RuntimeError, ValueError):
        return False


_ACCESS_PROMPTED = False
_ACCESS_DENIED = (
    "「设备控制和数据访问」里的开关还是上一份 WowCursor 的。"
    "请先把 WowCursor 的开关关掉，再打开，然后完全退出并重新打开客户端。"
)


def ensure_accessibility():
    """Prompt once per launch. macOS applies the switch only to the next launch."""
    global _ACCESS_PROMPTED
    if accessibility_trusted(prompt=False):
        return True
    if not _ACCESS_PROMPTED:
        _ACCESS_PROMPTED = True
        accessibility_trusted(prompt=True)
    return False


def input_monitoring_allowed():
    preflight = getattr(Q, "CGPreflightListenEventAccess", None)
    return bool(preflight()) if preflight else None


@lru_cache(maxsize=1)
def _allow_background_cursor():
    # The public cursor APIs only affect foreground apps by default.
    # This optional WindowServer property applies to this process's connection.
    try:
        graphics = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        foundation = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        connection = graphics._CGSDefaultConnection
        set_property = graphics.CGSSetConnectionProperty
        cursor_in_background = ctypes.c_void_p.in_dll(foundation, "kCFBooleanTrue")
    except (OSError, AttributeError, ValueError):
        return
    connection.restype = ctypes.c_int
    set_property.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p]
    set_property.restype = ctypes.c_int
    foundation.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
    foundation.CFStringCreateWithCString.restype = ctypes.c_void_p
    foundation.CFRelease.argtypes = [ctypes.c_void_p]
    key = foundation.CFStringCreateWithCString(None, b"SetsCursorInBackground", 0x08000100)
    if key:
        try:
            connection_id = connection()
            set_property(connection_id, connection_id, key, cursor_in_background)
        finally:
            foundation.CFRelease(key)


class MacDevice:
    clipboard = MacClipboard
    name = "macOS"

    def __init__(self):
        self._tap = None
        self._runloop = None
        self._thread = None
        self._hidden = False
        self._parked = False
        self._associated = True
        self._anchor = (0, 0)
        self._buttons = {}
        self._mods = set()
        self._clicks = {}
        self._position = None

    def screen(self):
        rect = Q.CGDisplayBounds(Q.CGMainDisplayID())
        return Screen(int(rect.origin.x), int(rect.origin.y), int(rect.size.width), int(rect.size.height))

    def require_permission(self, capture=False):
        if not ensure_accessibility():
            raise RuntimeError(_ACCESS_DENIED)
        if capture and input_monitoring_allowed() is False:
            raise InputMonitoringRequired("启动主控需要监听本机键盘和鼠标。")

    def start(self, router, fail):
        self.require_permission(capture=True)
        _allow_background_cursor()
        ready = threading.Event()
        errors = []

        def event_handler(_proxy, kind, event, _context):
            try:
                if kind in (Q.kCGEventTapDisabledByTimeout, Q.kCGEventTapDisabledByUserInput):
                    if kind == Q.kCGEventTapDisabledByTimeout and self._tap:
                        Q.CGEventTapEnable(self._tap, True)
                    fail()
                    return event
                if Q.CGEventGetIntegerValueField(event, Q.kCGEventSourceUserData) == _MARKER:
                    return event
                number = Q.CGEventGetIntegerValueField
                blocked = False
                if kind in _MOVES:
                    pos = Q.CGEventGetLocation(event)
                    dx = number(event, Q.kCGMouseEventDeltaX)
                    dy = number(event, Q.kCGMouseEventDeltaY)
                    blocked = router.motion(int(pos.x), int(pos.y), dx, dy)
                    if blocked and router.active and self._associated:
                        Q.CGWarpMouseCursorPosition(self._anchor)
                elif kind in _MOUSE_DOWN + _MOUSE_UP:
                    button = int(number(event, Q.kCGMouseEventButtonNumber))
                    blocked = router.change("button", button, kind in _MOUSE_DOWN)
                elif kind == Q.kCGEventScrollWheel:
                    x = number(event, Q.kCGScrollWheelEventDeltaAxis2)
                    y = number(event, Q.kCGScrollWheelEventDeltaAxis1)
                    blocked = router.scroll(int(x) * 120, int(y) * 120)
                elif kind in (Q.kCGEventKeyDown, Q.kCGEventKeyUp, Q.kCGEventFlagsChanged):
                    key = MAC_NAMES.get(number(event, Q.kCGKeyboardEventKeycode))
                    flags = Q.CGEventGetFlags(event)
                    if key and kind == Q.kCGEventFlagsChanged:
                        if key == "CapsLock":
                            blocked = router.change("key", key, True)
                            router.change("key", key, False)
                        elif key in _MODIFIERS:
                            blocked = router.change("key", key, modifier_is_down(key, flags))
                    elif key:
                        # Key events carry modifier flags; sync before the letter so
                        # Cmd+C still maps if FlagsChanged was missed or ambiguous.
                        if kind == Q.kCGEventKeyDown:
                            self._sync_modifiers(router, flags)
                        blocked = router.change("key", key, kind == Q.kCGEventKeyDown)
                return None if blocked else event
            except Exception:
                fail()
                return event

        def run():
            try:
                kinds = _MOVES + _MOUSE_DOWN + _MOUSE_UP + (
                    Q.kCGEventScrollWheel, Q.kCGEventKeyDown, Q.kCGEventKeyUp, Q.kCGEventFlagsChanged,
                )
                mask = sum(1 << kind for kind in kinds)
                self._tap = Q.CGEventTapCreate(
                    Q.kCGHIDEventTap, Q.kCGHeadInsertEventTap, Q.kCGEventTapOptionDefault,
                    mask, event_handler, None,
                )
                if self._tap is None:
                    raise RuntimeError("macOS 仍未允许 WowCursor 监听键盘和鼠标。请完全退出后重新打开客户端。")
                source = Q.CFMachPortCreateRunLoopSource(None, self._tap, 0)
                self._runloop = Q.CFRunLoopGetCurrent()
                Q.CFRunLoopAddSource(self._runloop, source, Q.kCFRunLoopDefaultMode)
                Q.CGEventTapEnable(self._tap, True)
            except Exception as error:
                errors.append(error)
                ready.set()
                return
            ready.set()
            Q.CFRunLoopRun()
            Q.CFRunLoopRemoveSource(self._runloop, source, Q.kCFRunLoopDefaultMode)
            Q.CFMachPortInvalidate(self._tap)
            self._runloop = self._tap = None

        self._thread = threading.Thread(target=run, name="quartz-tap", daemon=True)
        self._thread.start()
        if not ready.wait(3):
            raise RuntimeError("启动 Quartz 事件监听超时。")
        if errors:
            raise errors[0]

    def stop(self):
        if self._runloop:
            Q.CFRunLoopStop(self._runloop)
        if self._thread:
            self._thread.join(timeout=1)
            self._thread = None
        self.restore_cursor()
        if not self._associated:
            Q.CGAssociateMouseAndMouseCursorPosition(True)
            self._associated = True
        self._show_captured_cursor()

    @staticmethod
    def _sync_modifiers(router, flags):
        families = (
            ("MetaLeft", "MetaRight", Q.kCGEventFlagMaskCommand, 0x08, 0x10),
            ("ControlLeft", "ControlRight", Q.kCGEventFlagMaskControl, 0x01, 0x2000),
            ("AltLeft", "AltRight", Q.kCGEventFlagMaskAlternate, 0x20, 0x40),
            ("ShiftLeft", "ShiftRight", Q.kCGEventFlagMaskShift, 0x02, 0x04),
        )
        for left, right, mask, left_bit, right_bit in families:
            if flags & left_bit:
                states = ((left, True), (right, bool(flags & right_bit)))
            elif flags & right_bit:
                states = ((left, False), (right, True))
            elif flags & mask:
                # Aggregate mask only: attribute the hold to the left key.
                states = ((left, True), (right, False))
            else:
                states = ((left, False), (right, False))
            for name, down in states:
                held = ("key", name) in router.held
                if down != held:
                    router.change("key", name, down)

    def park_cursor(self):
        from PyObjCTools.AppHelper import callAfter

        self._parked = True
        # Moving the Mac's own mouse or trackpad also brings the cursor back.
        callAfter(self._apply_parked_cursor)

    def restore_cursor(self):
        if self._parked:
            from PyObjCTools.AppHelper import callAfter

            self._parked = False
            callAfter(self._apply_parked_cursor)

    def _apply_parked_cursor(self):
        from AppKit import NSCursor

        _allow_background_cursor()
        NSCursor.setHiddenUntilMouseMoves_(self._parked)

    def _show_captured_cursor(self):
        if self._hidden and Q.CGDisplayShowCursor(Q.CGMainDisplayID()) == 0:
            self._hidden = False

    def capture(self, active, x, y):
        if active:
            self._anchor = (x, y)
            self._associated = Q.CGAssociateMouseAndMouseCursorPosition(False) != 0
            if self._associated:
                Q.CGWarpMouseCursorPosition(self._anchor)
            if not self._hidden:
                self._hidden = Q.CGDisplayHideCursor(Q.CGMainDisplayID()) == 0
        else:
            if not self._associated:
                Q.CGAssociateMouseAndMouseCursorPosition(True)
                self._associated = True
            Q.CGWarpMouseCursorPosition((x, y))
            self._show_captured_cursor()

    def _post(self, event, flags=True):
        if event is None:
            return
        if flags:
            mask = 0
            for modifier in self._mods:
                family, device = _MODIFIERS[modifier]
                mask |= family | device
            Q.CGEventSetFlags(event, mask)
        Q.CGEventSetIntegerValueField(event, Q.kCGEventSourceUserData, _MARKER)
        Q.CGEventPost(Q.kCGHIDEventTap, event)

    def move(self, x, y):
        drag = next(iter(self._buttons), None)
        kind = Q.kCGEventMouseMoved if drag is None else _MOVES[min(drag, 2) + 1]
        point = (x, y)
        event = Q.CGEventCreateMouseEvent(None, kind, point, drag or 0)
        if event is not None and self._position is not None:
            Q.CGEventSetIntegerValueField(event, Q.kCGMouseEventDeltaX, x - self._position[0])
            Q.CGEventSetIntegerValueField(event, Q.kCGMouseEventDeltaY, y - self._position[1])
        self._position = point
        self._post(event)

    def button(self, button, down):
        import time
        from AppKit import NSEvent

        kinds = _MOUSE_DOWN if down else _MOUSE_UP
        point = self._position or Q.CGEventGetLocation(Q.CGEventCreate(None))
        if down:
            now = time.monotonic()
            timestamp, last, count = self._clicks.get(button, (0, point, 0))
            close = abs(point[0] - last[0]) <= 3 and abs(point[1] - last[1]) <= 3
            count = count + 1 if close and now - timestamp <= NSEvent.doubleClickInterval() else 1
            self._clicks[button] = (now, point, count)
            self._buttons[button] = count
        else:
            count = self._buttons.pop(button, 1)
        event = Q.CGEventCreateMouseEvent(None, kinds[min(button, 2)], point, button)
        if event is not None:
            Q.CGEventSetIntegerValueField(event, Q.kCGMouseEventClickState, count)
        self._post(event)

    def key(self, key, down, repeat):
        code = MAC.get(key)
        if code is None:
            return
        if key in _MODIFIERS:
            if down:
                self._mods.add(key)
            else:
                self._mods.discard(key)
        event = Q.CGEventCreateKeyboardEvent(None, code, down)
        if repeat and event is not None:
            Q.CGEventSetIntegerValueField(event, Q.kCGKeyboardEventAutorepeat, 1)
        self._post(event)

    def scroll(self, x, y):
        self._post(Q.CGEventCreateScrollWheelEvent(None, Q.kCGScrollEventUnitLine, 2, round(y / 120), round(x / 120)))
