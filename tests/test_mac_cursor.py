import sys
import unittest
from unittest.mock import Mock, call, patch

from backend.input import Router, Screen

if sys.platform == "darwin":
    from backend.platforms.mac import MacDevice


@unittest.skipUnless(sys.platform == "darwin", "requires Quartz")
class MacCursorTest(unittest.TestCase):
    def test_crossing_hides_the_dock_cursor_and_forwards_mouse_motion(self):
        device = MacDevice()
        messages = []
        router = Router(Screen(0, 0, 100, 100), device.capture, messages.append)
        router.attach(Screen(0, 0, 100, 100), "up")
        dock_override = Mock(return_value=0)
        timer, runloop = object(), object()
        device._cursor_timer, device._runloop = timer, runloop

        with patch("backend.platforms.mac.Q") as quartz, \
                patch("backend.platforms.mac._dock_cursor_control", return_value=dock_override):
            calls = Mock()
            calls.attach_mock(quartz, "quartz")
            calls.attach_mock(dock_override, "dock_override")
            quartz.CGAssociateMouseAndMouseCursorPosition.return_value = 0
            quartz.CGMainDisplayID.return_value = 1
            quartz.CGDisplayHideCursor.return_value = 0
            quartz.CGDisplayShowCursor.return_value = 0
            quartz.CFAbsoluteTimeGetCurrent.return_value = 10

            self.assertFalse(router.motion(50, 50, 0, -1))
            self.assertTrue(router.motion(50, 0, 0, -50))
            self.assertTrue(router.motion(50, 0, 9, -8))
            self.assertEqual(messages, [
                {"type": "enter", "x": 50, "y": 99},
                {"type": "move", "x": 59, "y": 91},
            ])
            self.assertEqual(calls.mock_calls, [
                call.quartz.CGAssociateMouseAndMouseCursorPosition(False),
                call.dock_override(True),
                call.quartz.CGMainDisplayID(),
                call.quartz.CGDisplayHideCursor(1),
                call.quartz.CFAbsoluteTimeGetCurrent(),
                call.quartz.CFRunLoopTimerSetNextFireDate(timer, 10.05),
                call.quartz.CFRunLoopAddTimer(runloop, timer, quartz.kCFRunLoopDefaultMode),
            ])

            calls.reset_mock()
            self.assertTrue(router.motion(50, 0, 0, 9))
            device.stop()
            self.assertEqual(calls.mock_calls, [
                call.quartz.CFRunLoopRemoveTimer(runloop, timer, quartz.kCFRunLoopDefaultMode),
                call.quartz.CGAssociateMouseAndMouseCursorPosition(True),
                call.quartz.CGWarpMouseCursorPosition((59, 8)),
                call.quartz.CGMainDisplayID(),
                call.quartz.CGDisplayShowCursor(1),
                call.dock_override(False),
                call.quartz.CFRunLoopStop(runloop),
            ])

    def test_stop_restores_the_cursor_without_the_dock_override(self):
        device = MacDevice()
        with patch("backend.platforms.mac.Q") as quartz, \
                patch("backend.platforms.mac._dock_cursor_control", return_value=None):
            quartz.CGAssociateMouseAndMouseCursorPosition.return_value = 0
            quartz.CGMainDisplayID.return_value = 1
            quartz.CGDisplayHideCursor.return_value = 0
            quartz.CGDisplayShowCursor.return_value = 0

            device.capture(True, 50, 50)
            device.stop()
            self.assertEqual(quartz.method_calls, [
                call.CGAssociateMouseAndMouseCursorPosition(False),
                call.CGMainDisplayID(),
                call.CGDisplayHideCursor(1),
                call.CGAssociateMouseAndMouseCursorPosition(True),
                call.CGMainDisplayID(),
                call.CGDisplayShowCursor(1),
            ])

    def test_remote_cursor_is_hidden_again_if_macos_makes_it_visible(self):
        device = MacDevice()
        router = Router(Screen(0, 0, 100, 100), device.capture, lambda message: None)
        router.attach(Screen(0, 0, 100, 100), "right")
        cursor_is_visible = Mock(side_effect=[False, True, False])

        with patch("backend.platforms.mac.Q") as quartz, \
                patch("backend.platforms.mac._dock_cursor_control", return_value=None):
            quartz.CGAssociateMouseAndMouseCursorPosition.return_value = 0
            quartz.CGMainDisplayID.return_value = 1
            quartz.CGDisplayHideCursor.return_value = 0
            quartz.CGDisplayShowCursor.return_value = 0
            router.motion(50, 50, 1, 0)
            self.assertTrue(router.motion(99, 50, 49, 0))

            quartz.reset_mock()
            for _ in range(3):
                device._refresh_captured_cursor(router, cursor_is_visible)
            self.assertEqual(quartz.method_calls, [
                call.CGMainDisplayID(),
                call.CGDisplayShowCursor(1),
                call.CGMainDisplayID(),
                call.CGDisplayHideCursor(1),
            ])

            router.detach()
            quartz.reset_mock()
            cursor_is_visible.reset_mock()
            device._refresh_captured_cursor(router, cursor_is_visible)
            cursor_is_visible.assert_not_called()
            self.assertEqual(quartz.method_calls, [])
