import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


def normalize_device_name(value):
    if isinstance(value, str):
        name = value.strip()
        if 1 <= len(name) <= 80 and name.isprintable():
            return name
    return None


def device_name_path():
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path.home() / "Library" / "Application Support"
    return base / "WowCursor" / "device.json"


def load_device_name(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return normalize_device_name(data.get("name")) if isinstance(data, dict) else None


def save_device_name(path, name):
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as directory:
        pending = Path(directory) / path.name
        pending.write_text(json.dumps({"name": name}, ensure_ascii=False), encoding="utf-8")
        pending.replace(path)
