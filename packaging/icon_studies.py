#!/usr/bin/env python3
"""Three quieter WowCursor icon studies. No outlines, no clip-art stands."""

from pathlib import Path

import Quartz
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "packaging" / "icons" / "options"
SIZE = 1024

INK = (36 / 255, 28 / 255, 40 / 255, 1)
PAPER = (247 / 255, 242 / 255, 234 / 255, 1)
ROSE = (244 / 255, 168 / 255, 190 / 255, 1)
ROSE_DEEP = (232 / 255, 140 / 255, 168 / 255, 1)
BUTTER = (246 / 255, 204 / 255, 106 / 255, 1)
MINT = (142 / 255, 214 / 255, 196 / 255, 1)
INK_TOP = (58 / 255, 48 / 255, 66 / 255, 1)
INK_BOTTOM = (28 / 255, 22 / 255, 34 / 255, 1)

# Classic upright pointer. Uniform scale, vertical left edge, one clean tail.
POINTER = ((8, 3), (8, 26), (13, 21), (18, 29), (21, 27), (16, 19), (23, 19))
POINTER_W = 15
POINTER_H = 26


def _color(value):
    return Quartz.CGColorCreateGenericRGB(*value)


def _background(ctx, color):
    Quartz.CGContextSetFillColorWithColor(ctx, _color(color))
    Quartz.CGContextFillRect(ctx, Quartz.CGRectMake(0, 0, SIZE, SIZE))


def _gradient(ctx, top, bottom):
    space = Quartz.CGColorSpaceCreateDeviceRGB()
    gradient = Quartz.CGGradientCreateWithColors(space, [_color(bottom), _color(top)], [0.0, 1.0])
    Quartz.CGContextDrawLinearGradient(ctx, gradient, (0, 0), (0, SIZE), 0)


def _ydown(ctx):
    Quartz.CGContextSaveGState(ctx)
    Quartz.CGContextTranslateCTM(ctx, 0, SIZE)
    Quartz.CGContextScaleCTM(ctx, 1, -1)


def _fill(ctx, points, color):
    path = Quartz.CGPathCreateMutable()
    Quartz.CGPathMoveToPoint(path, None, points[0][0], points[0][1])
    for x, y in points[1:]:
        Quartz.CGPathAddLineToPoint(path, None, x, y)
    Quartz.CGPathCloseSubpath(path)
    Quartz.CGContextAddPath(ctx, path)
    Quartz.CGContextSetFillColorWithColor(ctx, _color(color))
    Quartz.CGContextFillPath(ctx)


def _cursor(ctx, cx, cy, height, color):
    """A compact system pointer: sharp tip, short tail, no kinked stem."""
    scale = height / 18.3
    ox = cx - 12.14 * scale
    oy = cy - 12.0 * scale

    def x(value):
        return ox + value * scale

    def y(value):
        return oy + value * scale

    path = Quartz.CGPathCreateMutable()
    Quartz.CGPathMoveToPoint(path, None, x(5.5), y(2.0))
    Quartz.CGPathAddLineToPoint(path, None, x(5.5), y(20.8))
    Quartz.CGPathAddCurveToPoint(path, None, x(5.5), y(21.25), x(6.04), y(21.47), x(6.35), y(21.15))
    Quartz.CGPathAddLineToPoint(path, None, x(11.21), y(16.29))
    Quartz.CGPathAddArcToPoint(path, None, x(11.36), y(16.14), x(19.6), y(16.14), 0.45 * scale)
    Quartz.CGPathAddArcToPoint(path, None, x(19.63), y(16.14), x(5.5), y(2.0), 0.7 * scale)
    Quartz.CGPathCloseSubpath(path)
    Quartz.CGContextAddPath(ctx, path)
    Quartz.CGContextSetFillColorWithColor(ctx, _color(color))
    Quartz.CGContextFillPath(ctx)


def _window(ctx, x, y, w, h, radius, color):
    path = Quartz.CGPathCreateMutable()
    Quartz.CGPathAddRoundedRect(path, None, Quartz.CGRectMake(x, y, w, h), radius, radius)
    Quartz.CGContextAddPath(ctx, path)
    Quartz.CGContextSetFillColorWithColor(ctx, _color(color))
    Quartz.CGContextFillPath(ctx)


def windows(ctx, ground, back, front):
    if ground == "ink":
        _gradient(ctx, INK_TOP, INK_BOTTOM)
    else:
        _background(ctx, PAPER)
    _ydown(ctx)
    _window(ctx, 132, 148, 560, 430, 84, back)
    _window(ctx, 332, 430, 560, 430, 84, front)
    Quartz.CGContextRestoreGState(ctx)


def _dot(ctx, cx, cy, radius, color):
    Quartz.CGContextSetFillColorWithColor(ctx, _color(color))
    Quartz.CGContextFillEllipseInRect(ctx, Quartz.CGRectMake(cx - radius, cy - radius, radius * 2, radius * 2))


def _screen(ctx, x, y, w, h, bezel, glass, stand):
    _window(ctx, x, y, w, h, 52, bezel)
    pad_x, pad_top, pad_bottom = 30, 26, 48
    _window(ctx, x + pad_x, y + pad_top, w - pad_x * 2, h - pad_top - pad_bottom, 26, glass)
    if not stand:
        return
    neck_w, neck_h = 24, 28
    base_w, base_h = w * 0.36, 18
    nx = x + (w - neck_w) / 2
    ny = y + h - 2
    Quartz.CGContextSetFillColorWithColor(ctx, _color(bezel))
    Quartz.CGContextFillRect(ctx, Quartz.CGRectMake(nx, ny, neck_w, neck_h))
    _window(ctx, x + (w - base_w) / 2, ny + neck_h - 4, base_w, base_h, base_h / 2, bezel)


def paper_windows(ctx):
    _background(ctx, (255 / 255, 211 / 255, 79 / 255, 1))
    _ydown(ctx)
    _screen(ctx, 132, 148, 560, 430, MINT, (232 / 255, 248 / 255, 244 / 255, 1), False)
    _screen(ctx, 332, 430, 560, 430, ROSE, (255 / 255, 236 / 255, 241 / 255, 1), True)
    # Faint cursor still on the back screen, solid one arrived on the front.
    start = (412, 356)
    end = (620, 662)
    for index, t in enumerate((0.28, 0.48, 0.68)):
        x = start[0] + (end[0] - start[0]) * t
        y = start[1] + (end[1] - start[1]) * t
        _dot(ctx, x, y, 16 - index * 2, (*INK[:3], 0.28 + index * 0.1))
    _cursor(ctx, *start, 124, (*INK[:3], 0.42))
    _cursor(ctx, *end, 156, INK)
    Quartz.CGContextRestoreGState(ctx)


def night_windows(ctx):
    windows(ctx, "ink", (232 / 255, 168 / 255, 188 / 255, 1), (244 / 255, 206 / 255, 122 / 255, 1))


def rose_cursor(ctx):
    _gradient(ctx, (255 / 255, 218 / 255, 226 / 255, 1), ROSE_DEEP)
    _ydown(ctx)
    _cursor(ctx, 512, 500, 520, INK)
    Quartz.CGContextRestoreGState(ctx)


STUDIES = (
    ("study-01-paper", "两扇窗", paper_windows),
    ("study-02-night", "夜色", night_windows),
    ("study-03-rose", "浅粉", rose_cursor),
)


def _save(image, path):
    url = Quartz.CFURLCreateFromFileSystemRepresentation(None, str(path).encode(), len(str(path)), False)
    dest = Quartz.CGImageDestinationCreateWithURL(url, "public.png", 1, None)
    Quartz.CGImageDestinationAddImage(dest, image, None)
    if not Quartz.CGImageDestinationFinalize(dest):
        raise RuntimeError(path)


def _render(draw):
    space = Quartz.CGColorSpaceCreateDeviceRGB()
    ctx = Quartz.CGBitmapContextCreate(None, SIZE, SIZE, 8, SIZE * 4, space, Quartz.kCGImageAlphaPremultipliedLast)
    Quartz.CGContextSetAllowsAntialiasing(ctx, True)
    Quartz.CGContextSetShouldAntialias(ctx, True)
    draw(ctx)
    return Quartz.CGBitmapContextCreateImage(ctx)


def _squircle(side):
    space = Quartz.CGColorSpaceCreateDeviceRGB()
    ctx = Quartz.CGBitmapContextCreate(None, side, side, 8, side * 4, space, Quartz.kCGImageAlphaPremultipliedLast)
    path = Quartz.CGPathCreateMutable()
    Quartz.CGPathAddRoundedRect(path, None, Quartz.CGRectMake(0, 0, side, side), side * 0.223, side * 0.223)
    Quartz.CGContextAddPath(ctx, path)
    Quartz.CGContextSetRGBFillColor(ctx, 1, 1, 1, 1)
    Quartz.CGContextFillPath(ctx)
    image = Quartz.CGBitmapContextCreateImage(ctx)
    raw = bytes(Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(image)))
    return Image.frombytes("RGBA", (side, side), raw).transpose(Image.Transpose.FLIP_TOP_BOTTOM).getchannel("A")


def sheet(items):
    side = 320
    gap = 72
    pad = 72
    width = pad * 2 + len(items) * side + (len(items) - 1) * gap
    height = pad + side + 96
    canvas = Image.new("RGB", (width, height), (28, 30, 36))
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.truetype("/System/Library/Fonts/Hiragino Sans GB.ttc", 30, index=0)
    mask = _squircle(side)
    for index, (path, title) in enumerate(items):
        icon = Image.open(path).convert("RGBA").resize((side, side), Image.Resampling.LANCZOS)
        icon.putalpha(mask)
        x = pad + index * (side + gap)
        canvas.paste(icon, (x, pad), icon)
        label = f"{index + 1}  {title}"
        box = draw.textbbox((0, 0), label, font=font)
        draw.text((x + (side - (box[2] - box[0])) / 2, pad + side + 28), label, fill=(244, 241, 235), font=font)
    dest = OUT / "studies.png"
    canvas.save(dest)
    return dest


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    saved = []
    for slug, title, draw in STUDIES:
        path = OUT / f"{slug}.png"
        _save(_render(draw), path)
        saved.append((path, title))
    print(sheet(saved))


if __name__ == "__main__":
    main()
