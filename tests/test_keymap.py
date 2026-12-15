import json
import unittest

from pathlib import Path
from tempfile import TemporaryDirectory

from backend.keymap import (
    ChordMapper,
    DEFAULT_KEYMAP,
    enabled_mappings,
    load_keymap,
    normalize_keymap,
    save_keymap,
    should_swap_primary,
)
try:
    from backend.platforms.mac import modifier_is_down
except ImportError:  # Windows CI has no Quartz.
    modifier_is_down = None


class KeymapTest(unittest.TestCase):
    def test_default_mappings_include_editing_shortcuts(self):
        keymap = normalize_keymap(None)
        self.assertEqual(
            [(item["label"], item["win"]["key"], item["mac"]["mods"]) for item in keymap["mappings"]],
            [
                ("复制", "KeyC", ["Meta"]),
                ("粘贴", "KeyV", ["Meta"]),
                ("剪切", "KeyX", ["Meta"]),
                ("撤销", "KeyZ", ["Meta"]),
                ("全选", "KeyA", ["Meta"]),
                ("查找", "KeyF", ["Meta"]),
                ("保存", "KeyS", ["Meta"]),
            ],
        )

    def test_migrates_legacy_formats(self):
        disabled = normalize_keymap({"swap_primary_modifier": False})
        self.assertEqual(len(disabled["mappings"]), len(DEFAULT_KEYMAP["mappings"]))
        self.assertTrue(all(not item["enabled"] for item in disabled["mappings"]))
        legacy = normalize_keymap({"mappings": [
            {"id": "copy", "label": "复制", "key": "KeyC", "enabled": True},
        ]})
        self.assertEqual(legacy["mappings"][0]["win"], {"mods": ["Control"], "key": "KeyC"})
        self.assertEqual(legacy["mappings"][0]["mac"], {"mods": ["Meta"], "key": "KeyC"})

    def test_load_backfills_defaults_for_legacy_keymap_files(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "keymap.json"
            path.write_text(
                '{"mappings":[{"id":"copy","label":"复制","enabled":true,'
                '"win":{"mods":["Control"],"key":"KeyC"},'
                '"mac":{"mods":["Meta"],"key":"KeyC"}},'
                '{"id":"paste","label":"粘贴","enabled":true,'
                '"win":{"mods":["Control"],"key":"KeyV"},'
                '"mac":{"mods":["Meta"],"key":"KeyV"}},'
                '{"id":"cut","label":"剪切","enabled":true,'
                '"win":{"mods":["Control"],"key":"KeyX"},'
                '"mac":{"mods":["Meta"],"key":"KeyX"}}]}',
                encoding="utf-8",
            )
            loaded = load_keymap(path)
            expected = ["copy", "paste", "cut", "undo", "select-all", "find", "save"]
            self.assertEqual([item["id"] for item in loaded["mappings"]], expected)
            saved = save_keymap(path, loaded)
            self.assertEqual(saved["version"], 3)
            again = load_keymap(path)
            self.assertEqual([item["id"] for item in again["mappings"]], expected)

    def test_load_adds_new_defaults_without_overwriting_version_two_settings(self):
        saved_copy = {**DEFAULT_KEYMAP["mappings"][0], "enabled": False}
        custom = {
            "id": "custom", "label": "自定义", "enabled": True,
            "win": {"mods": ["Control"], "key": "KeyA"},
            "mac": {"mods": ["Meta"], "key": "KeyK"},
        }
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "keymap.json"
            path.write_text(json.dumps({"version": 2, "mappings": [saved_copy, custom]}), encoding="utf-8")
            loaded = load_keymap(path)
            self.assertEqual(loaded["mappings"][:2], [saved_copy, custom])
            self.assertEqual([item["id"] for item in loaded["mappings"]], ["copy", "custom", "find", "save"])

            saved = {"mappings": loaded["mappings"][:-1]}
            save_keymap(path, saved)
            self.assertEqual(load_keymap(path), saved)

    def test_rejects_duplicate_chords(self):
        keymap = normalize_keymap({
            "mappings": [
                {
                    "id": "a", "label": "复制", "enabled": True,
                    "win": {"mods": ["Control"], "key": "KeyC"},
                    "mac": {"mods": ["Meta"], "key": "KeyC"},
                },
                {
                    "id": "b", "label": "重复", "enabled": True,
                    "win": {"mods": ["Control"], "key": "KeyC"},
                    "mac": {"mods": ["Meta"], "key": "KeyA"},
                },
            ],
        })
        self.assertEqual(len(keymap["mappings"]), 1)

    def test_only_swaps_between_win_and_mac(self):
        self.assertTrue(should_swap_primary("macOS", "Windows"))
        self.assertFalse(should_swap_primary("macOS", "macOS"))

    def test_allows_single_key_without_modifiers(self):
        keymap = normalize_keymap({"mappings": [
            {
                "id": "a", "label": "单键", "enabled": True,
                "win": {"mods": [], "key": "KeyA"},
                "mac": {"mods": [], "key": "KeyB"},
            },
        ]})
        self.assertEqual(keymap["mappings"][0]["win"]["mods"], [])
        self.assertEqual(keymap["mappings"][0]["mac"]["key"], "KeyB")

        mapper = ChordMapper()
        self.assertEqual(mapper.translate(
            {"type": "key", "key": "KeyA", "down": True, "repeat": False},
            "Windows", "macOS", enabled_mappings(keymap),
        ), [
            {"type": "key", "key": "KeyB", "down": True, "repeat": False},
        ])

    @unittest.skipUnless(modifier_is_down, "macOS only")
    def test_modifier_is_down_falls_back_without_device_bits(self):
        command = 0x100000  # kCGEventFlagMaskCommand
        self.assertTrue(modifier_is_down("MetaLeft", command | 0x08))
        self.assertFalse(modifier_is_down("MetaLeft", command | 0x10))
        self.assertTrue(modifier_is_down("MetaLeft", command))
        self.assertFalse(modifier_is_down("MetaLeft", 0))

    def test_mapper_swaps_primary_for_copy_paste(self):
        mappings = enabled_mappings({"mappings": [
            {
                "id": "copy", "label": "复制", "enabled": True,
                "win": {"mods": ["Control"], "key": "KeyC"},
                "mac": {"mods": ["Meta"], "key": "KeyC"},
            },
        ]})
        mapper = ChordMapper()
        self.assertEqual(mapper.translate(
            {"type": "key", "key": "MetaLeft", "down": True, "repeat": False},
            "macOS", "Windows", mappings,
        ), [])
        self.assertEqual(mapper.translate(
            {"type": "key", "key": "KeyC", "down": True, "repeat": False},
            "macOS", "Windows", mappings,
        ), [
            {"type": "key", "key": "ControlLeft", "down": True, "repeat": False},
            {"type": "key", "key": "KeyC", "down": True, "repeat": False},
        ])
        self.assertEqual(mapper.translate(
            {"type": "key", "key": "KeyC", "down": False, "repeat": False},
            "macOS", "Windows", mappings,
        ), [
            {"type": "key", "key": "KeyC", "down": False, "repeat": False},
            {"type": "key", "key": "ControlLeft", "down": False, "repeat": False},
        ])
        self.assertEqual(mapper.translate(
            {"type": "key", "key": "MetaLeft", "down": False, "repeat": False},
            "macOS", "Windows", mappings,
        ), [])

        mapper = ChordMapper()
        self.assertEqual(mapper.translate(
            {"type": "key", "key": "ControlLeft", "down": True, "repeat": False},
            "Windows", "macOS", mappings,
        ), [])
        self.assertEqual(mapper.translate(
            {"type": "key", "key": "KeyV", "down": True, "repeat": False},
            "Windows", "macOS", enabled_mappings({"mappings": [
                {
                    "id": "paste", "label": "粘贴", "enabled": True,
                    "win": {"mods": ["Control"], "key": "KeyV"},
                    "mac": {"mods": ["Meta"], "key": "KeyV"},
                },
            ]}),
        ), [
            {"type": "key", "key": "MetaLeft", "down": True, "repeat": False},
            {"type": "key", "key": "KeyV", "down": True, "repeat": False},
        ])

        mapper = ChordMapper()
        self.assertEqual(mapper.translate(
            {"type": "key", "key": "MetaLeft", "down": True, "repeat": False},
            "macOS", "Windows", mappings,
        ), [])
        self.assertEqual(mapper.translate(
            {"type": "key", "key": "KeyA", "down": True, "repeat": False},
            "macOS", "Windows", mappings,
        ), [
            {"type": "key", "key": "MetaLeft", "down": True, "repeat": False},
            {"type": "key", "key": "KeyA", "down": True, "repeat": False},
        ])

    def test_switches_between_native_and_mapped_chords_without_releasing_modifier(self):
        mappings = enabled_mappings(DEFAULT_KEYMAP)
        for host, peer, original, translated in (
            ("Windows", "macOS", "ControlRight", "MetaLeft"),
            ("macOS", "Windows", "MetaRight", "ControlLeft"),
        ):
            with self.subTest(host=host):
                mapper = ChordMapper()

                def key(name, down=True):
                    event = {"type": "key", "key": name, "down": down}
                    return [(m["key"], m["down"]) for m in mapper.translate(event, host, peer, mappings)]

                self.assertEqual(key(original), [])
                self.assertEqual(key("KeyB"), [(original, True), ("KeyB", True)])
                self.assertEqual(key("KeyB", False), [("KeyB", False)])
                self.assertEqual(key("KeyC"), [(original, False), (translated, True), ("KeyC", True)])
                self.assertEqual(key("KeyC", False), [("KeyC", False), (translated, False)])
                self.assertEqual(key("KeyV"), [(translated, True), ("KeyV", True)])
                self.assertEqual(key("KeyV", False), [("KeyV", False), (translated, False)])
                self.assertEqual(key(original, False), [])

    def test_new_editing_shortcuts_translate_both_directions(self):
        mappings = enabled_mappings(DEFAULT_KEYMAP)
        for host, peer, source, target in (
            ("Windows", "macOS", "ControlLeft", "MetaLeft"),
            ("macOS", "Windows", "MetaLeft", "ControlLeft"),
        ):
            for key in ("KeyA", "KeyF", "KeyS"):
                with self.subTest(host=host, key=key):
                    mapper = ChordMapper()
                    self.assertEqual(mapper.translate({"type": "key", "key": source, "down": True},
                                                      host, peer, mappings), [])
                    pressed = mapper.translate({"type": "key", "key": key, "down": True}, host, peer, mappings)
                    released = mapper.translate({"type": "key", "key": key, "down": False}, host, peer, mappings)
                    self.assertEqual([(event["key"], event["down"]) for event in pressed + released],
                                     [(target, True), (key, True), (key, False), (target, False)])

    def test_custom_mapping_releases_same_key_after_settings_change(self):
        mapper = ChordMapper()
        mappings = enabled_mappings({"mappings": [{
            "id": "custom", "label": "示例",
            "win": {"mods": ["Control", "Shift"], "key": "KeyC"},
            "mac": {"mods": ["Alt"], "key": "KeyX"},
        }]})

        def key(name, down=True, rules=mappings):
            event = {"type": "key", "key": name, "down": down}
            return [(m["key"], m["down"]) for m in mapper.translate(event, "Windows", "macOS", rules)]

        self.assertEqual(key("ControlLeft"), [])
        self.assertEqual(key("ShiftLeft"), [("ShiftLeft", True)])
        self.assertEqual(key("KeyC"), [("ShiftLeft", False), ("AltLeft", True), ("KeyX", True)])
        self.assertEqual(key("KeyC", False, []), [("KeyX", False), ("AltLeft", False)])

    def test_mapper_resets_on_enter(self):
        mappings = enabled_mappings({"mappings": [
            {
                "id": "copy", "label": "复制", "enabled": True,
                "win": {"mods": ["Control"], "key": "KeyC"},
                "mac": {"mods": ["Meta"], "key": "KeyC"},
            },
        ]})
        mapper = ChordMapper()
        mapper.translate(
            {"type": "key", "key": "MetaLeft", "down": True, "repeat": False},
            "macOS", "Windows", mappings,
        )
        self.assertEqual(mapper.translate(
            {"type": "enter", "x": 1, "y": 1},
            "macOS", "Windows", mappings,
        ), [{"type": "enter", "x": 1, "y": 1}])
        self.assertEqual(mapper.translate(
            {"type": "key", "key": "KeyC", "down": True, "repeat": False},
            "macOS", "Windows", mappings,
        ), [
            {"type": "key", "key": "KeyC", "down": True, "repeat": False},
        ])


if __name__ == "__main__":
    unittest.main()
