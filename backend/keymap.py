import json
import os
from pathlib import Path
import re
import secrets
import sys
from tempfile import TemporaryDirectory


_KEY_PATTERN = re.compile(r"^Key[A-Z]$")
_MODS = ("Control", "Meta", "Alt", "Shift")
_MOD_KEYS = {
    "ControlLeft": "Control", "ControlRight": "Control",
    "MetaLeft": "Meta", "MetaRight": "Meta",
    "AltLeft": "Alt", "AltRight": "Alt",
    "ShiftLeft": "Shift", "ShiftRight": "Shift",
}
_MOD_SEND = {
    "Control": "ControlLeft",
    "Meta": "MetaLeft",
    "Alt": "AltLeft",
    "Shift": "ShiftLeft",
}
_LABEL_MAX = 20
_MAPPINGS_MAX = 40


def _chord(mods, key):
    return {"mods": list(mods), "key": key}


_EDITING_DEFAULTS = (
    {"id": "select-all", "label": "全选", "win": _chord(["Control"], "KeyA"), "mac": _chord(["Meta"], "KeyA"), "enabled": True},
    {"id": "find", "label": "查找", "win": _chord(["Control"], "KeyF"), "mac": _chord(["Meta"], "KeyF"), "enabled": True},
    {"id": "save", "label": "保存", "win": _chord(["Control"], "KeyS"), "mac": _chord(["Meta"], "KeyS"), "enabled": True},
)

DEFAULT_MAPPINGS = (
    {"id": "copy", "label": "复制", "win": _chord(["Control"], "KeyC"), "mac": _chord(["Meta"], "KeyC"), "enabled": True},
    {"id": "paste", "label": "粘贴", "win": _chord(["Control"], "KeyV"), "mac": _chord(["Meta"], "KeyV"), "enabled": True},
    {"id": "cut", "label": "剪切", "win": _chord(["Control"], "KeyX"), "mac": _chord(["Meta"], "KeyX"), "enabled": True},
    {"id": "undo", "label": "撤销", "win": _chord(["Control"], "KeyZ"), "mac": _chord(["Meta"], "KeyZ"), "enabled": True},
    *_EDITING_DEFAULTS,
)

DEFAULT_KEYMAP = {
    "mappings": [dict(item) for item in DEFAULT_MAPPINGS],
}
_KEYMAP_VERSION = 3


def normalize_chord(value):
    if not isinstance(value, dict):
        return None
    key = value.get("key")
    mods = value.get("mods")
    if not isinstance(key, str) or not _KEY_PATTERN.fullmatch(key):
        return None
    if not isinstance(mods, list):
        return None
    normalized = []
    for mod in mods:
        if mod not in _MODS or mod in normalized:
            return None
        normalized.append(mod)
    return {"mods": normalized, "key": key}


def chord_signature(chord):
    return frozenset(chord["mods"]), chord["key"]


def normalize_mapping(value):
    if not isinstance(value, dict):
        return None
    label = value.get("label")
    if not isinstance(label, str):
        return None
    text = label.strip()
    if not 1 <= len(text) <= _LABEL_MAX or not text.isprintable():
        return None

    win = normalize_chord(value.get("win"))
    mac = normalize_chord(value.get("mac"))
    if win is None and mac is None and isinstance(value.get("key"), str):
        # Legacy single-key Ctrl↔⌘ mappings.
        if not _KEY_PATTERN.fullmatch(value["key"]):
            return None
        win = _chord(["Control"], value["key"])
        mac = _chord(["Meta"], value["key"])
    if win is None or mac is None:
        return None

    mapping_id = value.get("id")
    if not isinstance(mapping_id, str) or not 1 <= len(mapping_id) <= 32 or not mapping_id.replace("-", "").isalnum():
        mapping_id = secrets.token_hex(8)
    return {
        "id": mapping_id,
        "label": text,
        "win": win,
        "mac": mac,
        "enabled": value.get("enabled", True) is not False,
    }


def normalize_keymap(value):
    if not isinstance(value, dict):
        return {"mappings": [dict(item) for item in DEFAULT_MAPPINGS]}

    raw = value.get("mappings")
    if raw is None and "swap_primary_modifier" in value:
        enabled = value.get("swap_primary_modifier") is not False
        return {
            "mappings": [{**dict(item), "enabled": enabled} for item in DEFAULT_MAPPINGS],
        }
    if not isinstance(raw, list):
        return {"mappings": [dict(item) for item in DEFAULT_MAPPINGS]}

    mappings = []
    seen_ids = set()
    seen_win = set()
    seen_mac = set()
    for item in raw[:_MAPPINGS_MAX]:
        mapping = normalize_mapping(item)
        if mapping is None or mapping["id"] in seen_ids:
            continue
        win_sig = chord_signature(mapping["win"])
        mac_sig = chord_signature(mapping["mac"])
        if win_sig in seen_win or mac_sig in seen_mac:
            continue
        seen_ids.add(mapping["id"])
        seen_win.add(win_sig)
        seen_mac.add(mac_sig)
        mappings.append(mapping)
    return {"mappings": mappings}


def enabled_mappings(keymap):
    return [item for item in normalize_keymap(keymap).get("mappings", []) if item.get("enabled")]


def keymap_path():
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path.home() / "Library" / "Application Support"
    return base / "WowCursor" / "keymap.json"


def _backfill_defaults(mappings, defaults):
    """Add newer built-in chords that older keymap files did not include."""
    result = [dict(item) for item in mappings]
    seen_ids = {item["id"] for item in result}
    seen_win = {chord_signature(item["win"]) for item in result}
    seen_mac = {chord_signature(item["mac"]) for item in result}
    for item in defaults:
        if len(result) >= _MAPPINGS_MAX:
            break
        if item["id"] in seen_ids:
            continue
        win_sig = chord_signature(item["win"])
        mac_sig = chord_signature(item["mac"])
        if win_sig in seen_win or mac_sig in seen_mac:
            continue
        result.append(dict(item))
        seen_ids.add(item["id"])
        seen_win.add(win_sig)
        seen_mac.add(mac_sig)
    return result


def load_keymap(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"mappings": [dict(item) for item in DEFAULT_MAPPINGS]}
    keymap = normalize_keymap(data)
    version = data.get("version") if isinstance(data, dict) else None
    if not isinstance(version, int) or version < 2:
        keymap["mappings"] = _backfill_defaults(keymap["mappings"], DEFAULT_MAPPINGS)
    elif version == 2:
        keymap["mappings"] = _backfill_defaults(keymap["mappings"], _EDITING_DEFAULTS)
    return keymap


def save_keymap(path, keymap):
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"version": _KEYMAP_VERSION, **normalize_keymap(keymap)}
    with TemporaryDirectory(dir=path.parent) as directory:
        pending = Path(directory) / path.name
        pending.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        pending.replace(path)
    return payload


def primary_families(os_name):
    if os_name == "macOS":
        return "mac"
    if os_name == "Windows":
        return "win"
    return None


def should_swap_primary(host_os, peer_os):
    left, right = primary_families(host_os), primary_families(peer_os)
    return bool(left and right and left != right)


def _key_event(key, down, repeat=False):
    return {"type": "key", "key": key, "down": down, "repeat": repeat}


class ChordMapper:
    """Track physical keys separately from keys held on the remote computer."""

    def __init__(self):
        self.held_mods = {}
        self.sent_mods = {}  # Keep press order for deterministic releases.
        self.pressed = {}

    def reset(self):
        self.held_mods.clear()
        self.sent_mods.clear()
        self.pressed.clear()

    def _set_modifiers(self, wanted):
        events = []
        for key in tuple(self.sent_mods):
            if key not in wanted:
                events.append(_key_event(key, False))
                del self.sent_mods[key]
        for key in wanted:
            if key not in self.sent_mods:
                events.append(_key_event(key, True))
                self.sent_mods[key] = None
        return events

    def _mapped_modifiers(self, target_mods):
        result = []
        for family in target_mods:
            # Keep the side of a held modifier when the target uses the same family.
            physical = [key for key, held_family in self.held_mods.items() if held_family == family]
            result.extend(physical or [_MOD_SEND[family]])
        return result

    def _idle_modifiers(self):
        return [key for key in self.sent_mods if key in self.held_mods]

    def translate(self, message, host_os, peer_os, mappings):
        kind = message["type"]
        if kind in ("leave", "enter"):
            self.reset()
            return [message]
        if not should_swap_primary(host_os, peer_os):
            return [message]
        if kind in ("button", "scroll") and not self.pressed:
            return [*self._set_modifiers(self.held_mods), message]
        if kind != "key":
            return [message]

        host_side, peer_side = primary_families(host_os), primary_families(peer_os)
        key, down = message["key"], message["down"]
        if key in _MOD_KEYS:
            if down == (key in self.held_mods):
                return []
            wanted = self._idle_modifiers()
            if down:
                family = self.held_mods[key] = _MOD_KEYS[key]
                if key not in wanted and (not mappings or family not in ("Control", "Meta")):
                    wanted.append(key)
            else:
                self.held_mods.pop(key, None)
                if key in wanted:
                    wanted.remove(key)
            return self._set_modifiers(wanted)

        if not down:
            target = self.pressed.pop(key, None)
            if target is None or target in self.pressed.values():
                return []
            events = [_key_event(target, False)]
            if not self.pressed:
                events.extend(self._set_modifiers(self._idle_modifiers()))
            return events

        physical = frozenset(self.held_mods.values()), key
        match = next((entry[peer_side] for entry in mappings
                      if chord_signature(entry[host_side]) == physical), None)
        previous = self.pressed.get(key)
        target = previous or (match["key"] if match else key)
        if match and match["key"] == target:
            mods = self._mapped_modifiers(match["mods"])
        else:
            mods = self.held_mods
        self.pressed[key] = target
        return [*self._set_modifiers(mods), _key_event(target, True, previous is not None)]
