import sys
import unittest
from unittest.mock import patch

if sys.platform == "darwin":
    import Quartz as Q
    from AppKit import NSEvent, NSEventTypeSystemDefined

    from backend.platforms.keys import MAC
    from backend.platforms.mac import MacDevice


@unittest.skipUnless(sys.platform == "darwin", "requires Quartz and AppKit")
class MacFunctionKeysTest(unittest.TestCase):
    def test_control_arrow_events_keep_native_flags_for_spaces_shortcuts(self):
        device = MacDevice()
        arrows = ("ArrowRight", "ArrowLeft")
        with patch.object(Q, "CGEventPost") as post:
            device.key("ControlLeft", True, False)
            for key in arrows:
                device.key(key, True, False)
                device.key(key, False, False)
            device.key("ControlLeft", False, False)
            device.key("KeyA", True, False)

        events = [call.args[1] for call in post.call_args_list]
        expected_flags = (Q.kCGEventFlagMaskControl | Q.kCGEventFlagMaskSecondaryFn |
                          Q.kCGEventFlagMaskNumericPad)
        self.assertEqual([Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode)
                          for event in events[1:5]], [MAC[key] for key in arrows for _ in range(2)])
        for event in events[1:5]:
            self.assertEqual(Q.CGEventGetFlags(event) & expected_flags, expected_flags)
        self.assertEqual(Q.CGEventGetFlags(events[-1]) & expected_flags, 0)

    def test_brightness_key_has_matching_press_repeat_and_release(self):
        device = MacDevice()
        with patch.object(device, "_use_standard_function_keys", return_value=False), \
                patch.object(Q, "CGEventPost") as post:
            device.key("F1", True, False)
            device.key("F1", True, True)
            device.key("ShiftLeft", True, False)
            device.key("F1", False, False)
            device.key("ShiftLeft", False, False)
            device.key("F2", True, False)
            device.key("F2", False, False)

        events = [NSEvent.eventWithCGEvent_(call.args[1]) for call in post.call_args_list]
        brightness = [event for event in events if event.type() == NSEventTypeSystemDefined]
        self.assertEqual([event.subtype() for event in brightness], [8] * 5)
        self.assertEqual([event.data1() for event in brightness], [0x30A00, 0x30A01, 0x30B00, 0x20A00, 0x20B00])

    def test_modified_f_keys_remain_function_keys_through_release(self):
        device = MacDevice()
        with patch.object(device, "_use_standard_function_keys", return_value=False), \
                patch.object(Q, "CGEventPost") as post:
            device.key("ControlLeft", True, False)
            device.key("F2", True, False)
            device.key("ControlLeft", False, False)
            device.key("F2", True, True)
            device.key("F2", False, False)

        f2_events = [post.call_args_list[index].args[1] for index in (1, 3, 4)]
        self.assertEqual([Q.CGEventGetType(event) for event in f2_events],
                         [Q.kCGEventKeyDown, Q.kCGEventKeyDown, Q.kCGEventKeyUp])
        self.assertTrue(Q.CGEventGetFlags(f2_events[0]) & Q.kCGEventFlagMaskControl)
        for event in f2_events:
            self.assertEqual(Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode), MAC["F2"])

    def test_top_row_uses_mac_system_events(self):
        device = MacDevice()
        with patch.object(device, "_use_standard_function_keys", return_value=False), \
                patch.object(Q, "CGEventPost") as post:
            for number in range(1, 13):
                device.key(f"F{number}", True, False)
                device.key(f"F{number}", False, False)

        events = [call.args[1] for call in post.call_args_list]
        self.assertEqual(len(events), 24)
        system_events = events[4:12]
        self.assertEqual([Q.CGEventGetType(event) for event in system_events],
                         [Q.kCGEventKeyDown, Q.kCGEventKeyUp] * 4)
        self.assertEqual([Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode)
                          for event in system_events[::2]], [0xA0, 0xB1, 0xB0, 0xB2])
        self.assertTrue(all(Q.CGEventGetFlags(event) & Q.kCGEventFlagMaskSecondaryFn
                            for event in system_events))
        media_events = [NSEvent.eventWithCGEvent_(event) for event in events[12::2]]
        self.assertEqual([event.type() for event in media_events], [NSEventTypeSystemDefined] * 6)
        self.assertEqual([event.data1() >> 16 for event in media_events], [20, 16, 19, 7, 1, 0])

    def test_standard_function_key_preference_preserves_f4(self):
        device = MacDevice()
        with patch.object(device, "_use_standard_function_keys", return_value=True), \
                patch.object(Q, "CGEventPost") as post:
            device.key("F4", True, False)
            device.key("F4", False, False)

        events = [call.args[1] for call in post.call_args_list]
        self.assertEqual([Q.CGEventGetType(event) for event in events], [Q.kCGEventKeyDown, Q.kCGEventKeyUp])
        self.assertEqual([Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode)
                          for event in events], [MAC["F4"], MAC["F4"]])
