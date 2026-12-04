import ctypes
import threading

import Quartz as Q

from ..input import Screen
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


class MacDevice:
    name = "macOS"

    def __init__(self):
        self._tap = None
        self._runloop = None
        self._thread = None
        self._hidden = False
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
        services = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        services.AXIsProcessTrusted.restype = ctypes.c_bool
        if not services.AXIsProcessTrusted():
            raise RuntimeError("请在 macOS「隐私与安全性 → 辅助功能」授权启动 WowCursor 的终端或 Python，然后重试。")
        if capture and hasattr(Q, "CGPreflightListenEventAccess") and not Q.CGPreflightListenEventAccess():
            Q.CGRequestListenEventAccess()
            raise RuntimeError("请在 macOS「隐私与安全性 → 输入监控」授权终端或 Python，重新启动客户端。")

    def start(self, router, fail):
        self.require_permission(capture=True)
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
                    if key and kind == Q.kCGEventFlagsChanged:
                        flags = Q.CGEventGetFlags(event)
                        if key == "CapsLock":
                            blocked = router.change("key", key, True)
                            router.change("key", key, False)
                        elif key in _MODIFIERS:
                            _, device_flag = _MODIFIERS[key]
                            blocked = router.change("key", key, bool(flags & device_flag))
                    elif key:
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
                    raise RuntimeError("macOS 未允许创建 Quartz 事件监听。请检查辅助功能和输入监控授权。")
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

    def capture(self, active, x, y):
        display = Q.CGMainDisplayID()
        if active:
            self._anchor = (x, y)
            self._hidden = Q.CGDisplayHideCursor(display) == 0
            self._associated = Q.CGAssociateMouseAndMouseCursorPosition(False) != 0
            if self._associated:
                Q.CGWarpMouseCursorPosition(self._anchor)
        else:
            if not self._associated:
                Q.CGAssociateMouseAndMouseCursorPosition(True)
                self._associated = True
            Q.CGWarpMouseCursorPosition((x, y))
            if self._hidden:
                Q.CGDisplayShowCursor(display)
                self._hidden = False

    def _post(self, event, flags=True):
        if event is None:
            return
        if flags:
            mask = 0
            for modifier in self._mods:
                mask |= _MODIFIERS[modifier][0]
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
