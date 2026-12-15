import sys
import unittest
from unittest.mock import patch

from backend.input import Receiver, Screen

if sys.platform == "darwin":
    import Quartz as Q
    from AppKit import NSEvent

    from backend.platforms.mac import MacDevice


@unittest.skipUnless(sys.platform == "darwin", "requires Quartz and AppKit")
class MacScrollTest(unittest.TestCase):
    def test_scroll_targets_the_latest_remote_cursor_position(self):
        device = MacDevice()
        with patch.object(device, "screen", return_value=Screen(100, 200, 500, 500)):
            receiver = Receiver(device)
        with patch.object(Q, "CGEventPost") as post:
            receiver.apply({"type": "enter", "x": 0, "y": 0})
            receiver.apply({"type": "move", "x": 123, "y": 234})
            receiver.apply({"type": "scroll", "x": 0, "y": -120})

        _, event = post.call_args.args
        location = Q.CGEventGetLocation(event)
        self.assertEqual((location.x, location.y), (223, 434))
        native = NSEvent.eventWithCGEvent_(event)
        self.assertEqual(native.scrollingDeltaY(), -1)
        self.assertFalse(native.hasPreciseScrollingDeltas())

    def test_sub_detent_scroll_preserves_direction_on_both_axes(self):
        device = MacDevice()
        for x, y, dx, dy in [(0, 60, 0, 5), (60, -30, 5, -3), (-1, 1, -1, 1)]:
            with self.subTest(x=x, y=y), patch.object(Q, "CGEventPost") as post:
                device.scroll(x, y)
                _, event = post.call_args.args
                native = NSEvent.eventWithCGEvent_(event)
                self.assertTrue(native.hasPreciseScrollingDeltas())
                self.assertEqual((native.scrollingDeltaX(), native.scrollingDeltaY()), (dx, dy))

    def test_windows_scroll_lines_apply_to_vertical_scroll(self):
        device = MacDevice()
        with patch.object(device, "screen", return_value=Screen(0, 0, 500, 500)), \
                patch.object(Q, "CGEventPost") as post:
            device.set_host_scroll_lines(5)
            device.scroll(120, -120)
            event = NSEvent.eventWithCGEvent_(post.call_args.args[1])
            self.assertEqual((event.scrollingDeltaX(), event.scrollingDeltaY()), (1, -5))

            device.key("ControlLeft", True, False)
            device.scroll(0, -120)
            event = NSEvent.eventWithCGEvent_(post.call_args.args[1])
            self.assertEqual(event.scrollingDeltaY(), -1)

    def test_windows_scroll_can_use_the_default_or_be_disabled(self):
        device = MacDevice()
        with patch.object(device, "screen", return_value=Screen(0, 0, 500, 500)), \
                patch.object(Q, "CGEventPost") as post:
            device.set_host_scroll_lines(None)
            device.scroll(0, -120)
            event = NSEvent.eventWithCGEvent_(post.call_args.args[1])
            self.assertEqual(event.scrollingDeltaY(), -3)

            # The scaled number is a multiple of 120, but the original event is precise.
            device.scroll(0, -40)
            event = NSEvent.eventWithCGEvent_(post.call_args.args[1])
            self.assertTrue(event.hasPreciseScrollingDeltas())
            self.assertEqual(event.scrollingDeltaY(), -10)

            device.set_host_scroll_lines(0)
            post.reset_mock()
            device.scroll(0, -120)
            post.assert_not_called()

            device.set_host_scroll_lines(0xFFFFFFFF)
            device.scroll(0, -120)
            event = NSEvent.eventWithCGEvent_(post.call_args.args[1])
            self.assertEqual(event.scrollingDeltaY(), -50)
