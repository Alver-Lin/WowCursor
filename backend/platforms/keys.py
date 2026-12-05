# Physical key names use the same vocabulary on both platforms. Values are
# macOS virtual keycodes and Windows Set 1 scan codes (0x100 marks E0).
_ROWS = {
    "Escape": (53, 0x01), "Backquote": (50, 0x29),
    "Digit1": (18, 0x02), "Digit2": (19, 0x03), "Digit3": (20, 0x04),
    "Digit4": (21, 0x05), "Digit5": (23, 0x06), "Digit6": (22, 0x07),
    "Digit7": (26, 0x08), "Digit8": (28, 0x09), "Digit9": (25, 0x0A),
    "Digit0": (29, 0x0B), "Minus": (27, 0x0C), "Equal": (24, 0x0D),
    "Backspace": (51, 0x0E), "Tab": (48, 0x0F),
    "KeyQ": (12, 0x10), "KeyW": (13, 0x11), "KeyE": (14, 0x12),
    "KeyR": (15, 0x13), "KeyT": (17, 0x14), "KeyY": (16, 0x15),
    "KeyU": (32, 0x16), "KeyI": (34, 0x17), "KeyO": (31, 0x18),
    "KeyP": (35, 0x19), "BracketLeft": (33, 0x1A), "BracketRight": (30, 0x1B),
    "Enter": (36, 0x1C), "ControlLeft": (59, 0x1D),
    "KeyA": (0, 0x1E), "KeyS": (1, 0x1F), "KeyD": (2, 0x20),
    "KeyF": (3, 0x21), "KeyG": (5, 0x22), "KeyH": (4, 0x23),
    "KeyJ": (38, 0x24), "KeyK": (40, 0x25), "KeyL": (37, 0x26),
    "Semicolon": (41, 0x27), "Quote": (39, 0x28), "Backslash": (42, 0x2B),
    "ShiftLeft": (56, 0x2A), "KeyZ": (6, 0x2C), "KeyX": (7, 0x2D),
    "KeyC": (8, 0x2E), "KeyV": (9, 0x2F), "KeyB": (11, 0x30),
    "KeyN": (45, 0x31), "KeyM": (46, 0x32), "Comma": (43, 0x33),
    "Period": (47, 0x34), "Slash": (44, 0x35), "ShiftRight": (60, 0x36),
    "AltLeft": (58, 0x38), "Space": (49, 0x39), "CapsLock": (57, 0x3A),
    "F1": (122, 0x3B), "F2": (120, 0x3C), "F3": (99, 0x3D),
    "F4": (118, 0x3E), "F5": (96, 0x3F), "F6": (97, 0x40),
    "F7": (98, 0x41), "F8": (100, 0x42), "F9": (101, 0x43),
    "F10": (109, 0x44), "F11": (103, 0x57), "F12": (111, 0x58),
    "Numpad0": (82, 0x52), "Numpad1": (83, 0x4F), "Numpad2": (84, 0x50),
    "Numpad3": (85, 0x51), "Numpad4": (86, 0x4B), "Numpad5": (87, 0x4C),
    "Numpad6": (88, 0x4D), "Numpad7": (89, 0x47), "Numpad8": (91, 0x48),
    "Numpad9": (92, 0x49), "NumpadDecimal": (65, 0x53),
    "NumpadAdd": (69, 0x4E), "NumpadSubtract": (78, 0x4A),
    "NumpadMultiply": (67, 0x37), "NumpadDivide": (75, 0x135),
    "NumpadEnter": (76, 0x11C), "AltRight": (61, 0x138),
    "ControlRight": (62, 0x11D), "MetaLeft": (55, 0x15B), "MetaRight": (54, 0x15C),
    "Home": (115, 0x147), "End": (119, 0x14F), "PageUp": (116, 0x149),
    "PageDown": (121, 0x151), "Insert": (114, 0x152), "Delete": (117, 0x153),
    "ArrowLeft": (123, 0x14B), "ArrowRight": (124, 0x14D),
    "ArrowDown": (125, 0x150), "ArrowUp": (126, 0x148),
    "IntlBackslash": (10, 0x56),
}

MAC = {key: codes[0] for key, codes in _ROWS.items()}
WIN = {key: codes[1] for key, codes in _ROWS.items()}
MAC_NAMES = {code: key for key, code in MAC.items()}
WIN_NAMES = {code: key for key, code in WIN.items()}
