#!/usr/bin/env python3
"""Render the WowCursor app icon.

macOS masks a full-bleed square itself, so the icns has no baked border,
padding, or outer shadow. Windows Explorer draws the bitmap as-is, so the
ico is the same artwork clipped to the Windows 11 rounded-square plate.
"""

import sys
from pathlib import Path

import Quartz
from PIL import Image, ImageChops, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from icon_studies import paper_windows

OUT = ROOT / "packaging" / "icons"
MASTER = 1024


def render(size):
    space = Quartz.CGColorSpaceCreateDeviceRGB()
    ctx = Quartz.CGBitmapContextCreate(
        None,
        size,
        size,
        8,
        size * 4,
        space,
        Quartz.kCGImageAlphaPremultipliedLast,
    )
    Quartz.CGContextScaleCTM(ctx, size / MASTER, size / MASTER)
    Quartz.CGContextSetAllowsAntialiasing(ctx, True)
    Quartz.CGContextSetShouldAntialias(ctx, True)
    Quartz.CGContextSetInterpolationQuality(ctx, Quartz.kCGInterpolationHigh)
    paper_windows(ctx)
    return Quartz.CGBitmapContextCreateImage(ctx)


def _save_png(image, path):
    url = Quartz.CFURLCreateFromFileSystemRepresentation(None, str(path).encode(), len(str(path).encode()), False)
    dest = Quartz.CGImageDestinationCreateWithURL(url, "public.png", 1, None)
    Quartz.CGImageDestinationAddImage(dest, image, None)
    if not Quartz.CGImageDestinationFinalize(dest):
        raise RuntimeError(f"failed to write {path}")


def _png(path):
    with Image.open(path) as image:
        return image.convert("RGBA").copy()


def build():
    OUT.mkdir(parents=True, exist_ok=True)
    master_path = OUT / "app.png"
    _save_png(render(MASTER), master_path)
    master = _png(master_path)

    iconset = OUT / "app.iconset"
    iconset.mkdir(exist_ok=True)
    for old in iconset.iterdir():
        if old.suffix.lower() == ".png":
            old.unlink()

    slots = {
        "icon_16x16.png": 16,
        "icon_16x16@2x.png": 32,
        "icon_32x32.png": 32,
        "icon_32x32@2x.png": 64,
        "icon_128x128.png": 128,
        "icon_128x128@2x.png": 256,
        "icon_256x256.png": 256,
        "icon_256x256@2x.png": 512,
        "icon_512x512.png": 512,
        "icon_512x512@2x.png": 1024,
    }
    for name, side in slots.items():
        if side == MASTER:
            master.save(iconset / name)
        else:
            _save_png(render(side), iconset / name)

    icns = OUT / "app.icns"
    import subprocess

    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(icns)], check=True)

    import io
    import struct

    ico_sizes = [16, 24, 32, 48, 64, 128, 256]
    pngs = []
    for side in ico_sizes:
        buffer = io.BytesIO()
        _windows_plate(_png_image(render(side))).save(buffer, format="PNG")
        pngs.append((side, buffer.getvalue()))
    _write_ico(OUT / "app.ico", pngs)
    return master_path


def _png_image(cgimage):
    from tempfile import NamedTemporaryFile

    with NamedTemporaryFile(suffix=".png") as handle:
        _save_png(cgimage, handle.name)
        with Image.open(handle.name) as image:
            return image.convert("RGBA").copy()


def _windows_plate(image):
    """Clip to a rounded square. Windows 11's plate radius is about 22% of the side."""
    side = image.width
    scale = 4
    big = side * scale
    radius = max(scale, round(side * 0.22 * scale))
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, big - 1, big - 1), radius=radius, fill=255)
    mask = mask.resize((side, side), Image.Resampling.LANCZOS)
    plated = image.copy()
    plated.putalpha(ImageChops.multiply(image.getchannel("A"), mask))
    return plated


def _write_ico(path, pngs):
    """Windows Vista-style icon: one PNG payload per size, including 256."""
    import struct

    count = len(pngs)
    header = struct.pack("<HHH", 0, 1, count)
    entries = b""
    payload = b""
    offset = 6 + 16 * count
    for side, png in pngs:
        dimension = 0 if side >= 256 else side
        entries += struct.pack("<BBBBHHII", dimension, dimension, 0, 0, 1, 32, len(png), offset)
        payload += png
        offset += len(png)
    path.write_bytes(header + entries + payload)


if __name__ == "__main__":
    print(build())
