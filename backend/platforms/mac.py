import ctypes
from functools import lru_cache, partial
import threading

import Quartz as Q

from ..input import Screen
from . import InputMonitoringRequired
from .mac_clipboard import MacClipboard
from .keys import MAC, MAC_NAMES


_MARKER = 0x574F5743
_CORE_GRAPHICS = "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
_CURSOR_VISIBILITY_DELAY = 0.05
_WHEEL_DELTA = 120
_SCROLL_POINTS_PER_LINE = 10
_WINDOWS_DEFAULT_SCROLL_LINES = 3
_WINDOWS_SCROLL_PAGE = 0xFFFFFFFF
_AUX_CONTROL_BUTTONS = 8  # NX_SUBTYPE_AUX_CONTROL_BUTTONS
_AUXILIARY_FUNCTION_KEYS = {
    "F1": 3, "F2": 2,  # Display brightness down / up
    "F7": 20, "F8": 16, "F9": 19,  # Rewind, play/pause, fast forward
    "F10": 7, "F11": 1, "F12": 0,  # Mute, volume down, volume up
}
_SYSTEM_FUNCTION_KEYCODES = {
    "F3": 0xA0,  # Mission Control
    "F4": 0xB1,  # Spotlight
    "F5": 0xB0,  # Dictation / Siri
    "F6": 0xB2,  # Do Not Disturb
}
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
_ARROW_KEYS = {"ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"}
_ARROW_KEY_FLAGS = Q.kCGEventFlagMaskSecondaryFn | Q.kCGEventFlagMaskNumericPad


def _wheel_points(delta):
    # Match Quartz's default of 10 points per line. Round up so small deltas still scroll.
    points = (abs(delta) * _SCROLL_POINTS_PER_LINE + _WHEEL_DELTA - 1) // _WHEEL_DELTA
    return -points if delta < 0 else points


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
        graphics = ctypes.CDLL(_CORE_GRAPHICS)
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


@lru_cache(maxsize=1)
def _dock_cursor_control():
    try:
        graphics = ctypes.CDLL(_CORE_GRAPHICS)
        connection = graphics._CGSDefaultConnection
        override = graphics.CGSSetDockCursorOverride
    except (OSError, AttributeError):
        return None
    connection.argtypes = []
    connection.restype = ctypes.c_int
    override.argtypes = [ctypes.c_int, ctypes.c_uint32]
    override.restype = ctypes.c_int
    return partial(override, connection())


@lru_cache(maxsize=1)
def _cursor_visibility():
    try:
        visible = ctypes.CDLL(_CORE_GRAPHICS).CGCursorIsVisible
    except (OSError, AttributeError):
        return None
    visible.argtypes = []
    visible.restype = ctypes.c_bool
    return visible


class MacDevice:
    clipboard = MacClipboard
    name = "macOS"

    def __init__(self):
        self._tap = None
        self._runloop = None
        self._thread = None
        self._cursor_timer = None
        self._hidden = False
        self._dock_cursor_overridden = False
        self._parked = False
        self._associated = True
        self._anchor = (0, 0)
        self._buttons = {}
        self._mods = set()
        self._system_function_keys = set()
        self._clicks = {}
        self._position = None
        self._host_scroll_lines = 1

    def screen(self):
        rect = Q.CGDisplayBounds(Q.CGMainDisplayID())
        return Screen(int(rect.origin.x), int(rect.origin.y), int(rect.size.width), int(rect.size.height))

    def set_host_scroll_lines(self, lines):
        if type(lines) is not int or not 0 <= lines <= _WINDOWS_SCROLL_PAGE:
            lines = _WINDOWS_DEFAULT_SCROLL_LINES
        # Approximate a page using the display height. The window sets its own viewport.
        page_lines = max(1, self.screen().height // _SCROLL_POINTS_PER_LINE)
        self._host_scroll_lines = min(lines, page_lines)

    def require_permission(self, capture=False):
        if not ensure_accessibility():
            raise RuntimeError(_ACCESS_DENIED)
        if capture and input_monitoring_allowed() is False:
            raise InputMonitoringRequired("启动主控需要监听本机键盘和鼠标。")

    def start(self, router, fail):
        self.require_permission(capture=True)
        _allow_background_cursor()
        _dock_cursor_control()
        cursor_is_visible = _cursor_visibility()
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
                    blocked = router.scroll(x * _WHEEL_DELTA, y * _WHEEL_DELTA)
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

        def check_cursor_once(timer, _info):
            # Disarm before checking so the same timer can be reused on the next crossing.
            Q.CFRunLoopRemoveTimer(Q.CFRunLoopGetCurrent(), timer, Q.kCFRunLoopDefaultMode)
            self._refresh_captured_cursor(router, cursor_is_visible)

        def run():
            timer = None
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
                if cursor_is_visible is not None:
                    timer = Q.CFRunLoopTimerCreate(
                        None, Q.CFAbsoluteTimeGetCurrent() + _CURSOR_VISIBILITY_DELAY,
                        _CURSOR_VISIBILITY_DELAY, 0, 0, check_cursor_once, None,
                    )
                Q.CGEventTapEnable(self._tap, True)
                self._cursor_timer = timer
            except Exception as error:
                errors.append(error)
                ready.set()
                return
            ready.set()
            try:
                Q.CFRunLoopRun()
            finally:
                if timer is not None:
                    Q.CFRunLoopTimerInvalidate(timer)
                self._cursor_timer = None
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
        if self._dock_cursor_overridden:
            self._dock_cursor_overridden = _dock_cursor_control()(False) != 0

    def _hide_captured_cursor(self):
        dock_cursor_control = _dock_cursor_control()
        if dock_cursor_control and not self._dock_cursor_overridden:
            self._dock_cursor_overridden = dock_cursor_control(True) == 0
        self._hidden = Q.CGDisplayHideCursor(Q.CGMainDisplayID()) == 0
        if not self._hidden:
            self._show_captured_cursor()

    def _refresh_captured_cursor(self, router, cursor_is_visible):
        with router.lock:
            if not router.active or (self._hidden and not cursor_is_visible()):
                return
            if self._hidden:
                # Balance the original hide before reasserting it.
                if Q.CGDisplayShowCursor(Q.CGMainDisplayID()) != 0:
                    return
                self._hidden = False
            self._hide_captured_cursor()

    def capture(self, active, x, y):
        timer, runloop = self._cursor_timer, self._runloop
        if active:
            self._anchor = (x, y)
            self._associated = Q.CGAssociateMouseAndMouseCursorPosition(False) != 0
            if self._associated:
                Q.CGWarpMouseCursorPosition(self._anchor)
            if not self._hidden:
                self._hide_captured_cursor()
            if timer is not None and runloop is not None:
                Q.CFRunLoopTimerSetNextFireDate(timer, Q.CFAbsoluteTimeGetCurrent() + _CURSOR_VISIBILITY_DELAY)
                Q.CFRunLoopAddTimer(runloop, timer, Q.kCFRunLoopDefaultMode)
        else:
            if timer is not None and runloop is not None:
                Q.CFRunLoopRemoveTimer(runloop, timer, Q.kCFRunLoopDefaultMode)
            if not self._associated:
                Q.CGAssociateMouseAndMouseCursorPosition(True)
                self._associated = True
            Q.CGWarpMouseCursorPosition((x, y))
            self._show_captured_cursor()

    def _post(self, event, flags=0):
        if event is None:
            return
        if flags is not None:
            for modifier in self._mods:
                family, device = _MODIFIERS[modifier]
                flags |= family | device
            Q.CGEventSetFlags(event, flags)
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
        if key in _AUXILIARY_FUNCTION_KEYS or key in _SYSTEM_FUNCTION_KEYCODES:
            if down and not repeat and not self._mods and not self._use_standard_function_keys():
                self._system_function_keys.add(key)
            if key in self._system_function_keys:
                if not down:
                    self._system_function_keys.remove(key)
                self._post_system_function_key(key, down, repeat)
                return
        if key in _MODIFIERS:
            if down:
                self._mods.add(key)
            else:
                self._mods.discard(key)
        event = Q.CGEventCreateKeyboardEvent(None, code, down)
        if repeat and event is not None:
            Q.CGEventSetIntegerValueField(event, Q.kCGKeyboardEventAutorepeat, 1)
        # WindowServer matches shortcuts such as switching Spaces against these arrow flags.
        self._post(event, flags=_ARROW_KEY_FLAGS if key in _ARROW_KEYS else 0)

    @staticmethod
    def _use_standard_function_keys():
        from Foundation import NSUserDefaults

        return NSUserDefaults.standardUserDefaults().boolForKey_("com.apple.keyboard.fnState")

    def _post_system_function_key(self, key, down, repeat):
        if key in _SYSTEM_FUNCTION_KEYCODES:
            event = Q.CGEventCreateKeyboardEvent(None, _SYSTEM_FUNCTION_KEYCODES[key], down)
            if event is not None:
                Q.CGEventSetFlags(event, Q.kCGEventFlagMaskSecondaryFn | Q.kCGEventFlagMaskNonCoalesced)
                if down and repeat:
                    Q.CGEventSetIntegerValueField(event, Q.kCGKeyboardEventAutorepeat, 1)
            self._post(event, flags=None)
            return

        from AppKit import NSEvent, NSEventTypeSystemDefined

        state = 0x0A00 if down else 0x0B00
        data = (_AUXILIARY_FUNCTION_KEYS[key] << 16) | state | int(down and repeat)
        event = NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
            NSEventTypeSystemDefined, (0, 0), state, 0, 0, None, _AUX_CONTROL_BUTTONS, data, -1,
        )
        self._post(event.CGEvent(), flags=None)

    def scroll(self, x, y):
        # The Windows line setting applies to unmodified vertical scrolling.
        vertical = y if self._mods else y * self._host_scroll_lines
        if not (x or vertical):
            return
        if x % _WHEEL_DELTA or (vertical and y % _WHEEL_DELTA):
            unit = Q.kCGScrollEventUnitPixel
            dx, dy = _wheel_points(x), _wheel_points(vertical)
        else:
            unit = Q.kCGScrollEventUnitLine
            dx, dy = x // _WHEEL_DELTA, vertical // _WHEEL_DELTA
        event = Q.CGEventCreateScrollWheelEvent(None, unit, 2, dy, dx)
        if event is not None and self._position is not None:
            Q.CGEventSetLocation(event, self._position)
        self._post(event)
