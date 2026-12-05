from dataclasses import dataclass
from threading import RLock
from typing import Callable, Optional


@dataclass(frozen=True)
class Screen:
    x: int
    y: int
    width: int
    height: int

    def clamp(self, x, y):
        return max(0, min(self.width - 1, x)), max(0, min(self.height - 1, y))


class Router:
    """Run synchronously on the native capture thread, with no network I/O."""

    def __init__(self, screen: Screen, capture: Callable, emit: Callable):
        self.screen = screen
        self.capture = capture
        self.emit = emit
        self.lock = RLock()
        self.target: Optional[Screen] = None
        self.edge = "right"
        self.offset = None
        self.active = False
        self.armed = False
        self.position = (0, 0)
        self.previous = None
        self.held = set()
        self.suppressed = set()

    def attach(self, target, edge, offset=None):
        with self.lock:
            self.target = target
            self.edge = edge
            self.offset = offset
            self.armed = False
            self.previous = None

    def detach(self):
        with self.lock:
            if self.active:
                self._return(*self.position, notify=False)
            self.target = None

    def _horizontal(self):
        return self.edge in ("left", "right")

    def _positive(self):
        return self.edge in ("right", "down")

    def _return(self, x, y, notify=True):
        if notify:
            self.emit({"type": "leave"})
        target = self.target or self.screen
        local = self.screen
        if self._horizontal():
            lx = local.width - 9 if self._positive() else 8
            ly = int(y * local.height / target.height) if self.offset is None else y + self.offset
        else:
            lx = int(x * local.width / target.width) if self.offset is None else x + self.offset
            ly = local.height - 9 if self._positive() else 8
        lx, ly = local.clamp(lx, ly)
        self.active = False
        self.armed = False
        self.previous = None
        point = local.x + lx, local.y + ly
        self.capture(False, *point)
        return point

    def motion(self, x, y, dx, dy):
        with self.lock:
            target = self.target
            if not target:
                return False

            if self.active:
                x = self.position[0] + dx
                y = self.position[1] + dy
                axis, span = (x, target.width) if self._horizontal() else (y, target.height)
                crossed = axis < 0 if self._positive() else axis >= span
                if self.offset is not None:
                    along, breadth = (y, self.screen.height) if self._horizontal() else (x, self.screen.width)
                    crossed = crossed and 0 <= along + self.offset < breadth
                if crossed and not self.held:
                    self._return(x, y)
                    return True
                point = target.clamp(x, y)
                if point != self.position:
                    self.position = point
                    self.emit({"type": "move", "x": point[0], "y": point[1]})
                return True

            local = self.screen
            x, y = x - local.x, y - local.y
            last, self.previous = self.previous, (x, y)
            axis, along = (x, y) if self._horizontal() else (y, x)
            span, breadth = (local.width, local.height) if self._horizontal() else (local.height, local.width)
            distance = span - 1 - axis if self._positive() else axis
            if 7 <= distance < span and 0 <= along < breadth:
                self.armed = True
            if not self.armed or last is None or self.held or not 0 <= along < breadth:
                return False

            old_axis = last[0] if self._horizontal() else last[1]
            approaching = axis > old_axis if self._positive() else axis < old_axis
            if distance > 1 or not approaching:
                return False

            target_breadth = target.height if self._horizontal() else target.width
            target_along = (int(along * target_breadth / breadth) if self.offset is None
                            else along - self.offset)
            if not 0 <= target_along < target_breadth:
                return False
            self._enter(target_along)
            return True

    def _enter(self, along):
        target, local = self.target, self.screen
        if self._horizontal():
            point = (0 if self._positive() else target.width - 1), along
        else:
            point = along, (0 if self._positive() else target.height - 1)
        self.position = target.clamp(*point)
        self.active = True
        self.capture(True, local.x + local.width // 2, local.y + local.height // 2)
        self.emit({"type": "enter", "x": self.position[0], "y": self.position[1]})

    def change(self, kind, value, down):
        with self.lock:
            entry = kind, value
            previously_down = entry in self.held
            if down:
                self.held.add(entry)
            else:
                self.held.discard(entry)
            if entry in self.suppressed and not self.active:
                if not down:
                    self.suppressed.discard(entry)
                return True
            if not self.active:
                return False

            modifiers = {key for entry_kind, key in self.held if entry_kind == "key"}
            emergency = (modifiers & {"ControlLeft", "ControlRight"}
                         and modifiers & {"AltLeft", "AltRight"})
            if kind == "key" and value == "Escape" and down and not previously_down and emergency:
                self.suppressed.add(entry)
                self._return(*self.position)
                return True
            if down:
                self.suppressed.add(entry)
            else:
                self.suppressed.discard(entry)
            field = "key" if kind == "key" else "button"
            self.emit({"type": kind, field: value, "down": down, "repeat": down and previously_down})
            return True

    def scroll(self, x, y):
        with self.lock:
            if not self.active:
                return False
            if x or y:
                self.emit({"type": "scroll", "x": x, "y": y})
            return True


class Receiver:
    def __init__(self, device):
        self.device = device
        self.screen = device.screen()
        self.active = False
        self.keys = set()
        self.buttons = set()
        self.point = None

    def apply(self, message):
        kind = message["type"]
        if kind == "leave":
            if self.active:
                self._release_input()
                self.device.park_cursor()
            return
        if kind == "enter":
            self._release_input()
            self.active = True
        if not self.active:
            return
        if kind in ("enter", "move"):
            x, y = self.screen.clamp(message["x"], message["y"])
            self.point = self.screen.x + x, self.screen.y + y
            self.device.move(*self.point)
            if kind == "enter":
                self.device.restore_cursor()
        elif kind in ("key", "button"):
            value, down = message[kind], message["down"]
            held = self.keys if kind == "key" else self.buttons
            if not down and value not in held:
                return
            if kind == "key":
                self.device.key(value, down, message.get("repeat", False))
            else:
                if down and value in held:
                    return
                self.device.button(value, down)
            if down:
                held.add(value)
            else:
                held.discard(value)
        elif kind == "scroll":
            self.device.scroll(message["x"], message["y"])

    def release(self):
        try:
            self._release_input()
        finally:
            self.device.stop()

    def _release_input(self):
        self.active = False
        keys, self.keys = self.keys, set()
        buttons, self.buttons = self.buttons, set()
        error = None
        for release, args in (
            [(self.device.button, (button, False)) for button in buttons]
            + [(self.device.key, (key, False, False)) for key in keys]
        ):
            try:
                release(*args)
            except (OSError, RuntimeError) as failure:
                error = failure
        if error:
            raise error
