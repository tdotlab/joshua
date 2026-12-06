"""Screenshots of a screen region, encoded as PNG with the standard library."""

import ctypes
import math
import struct
import zlib
from dataclasses import dataclass

from . import JoshuaError


@dataclass(frozen=True)
class Frame:
    png: bytes
    width: int          # size of the image handed to the agent
    height: int
    source_width: int   # size of the area on screen
    source_height: int
    blank: bool         # every pixel black, which usually means capture failed


def scaled_size(width, height, max_width):
    if width <= max_width:
        return width, height
    return max_width, max(1, round(height * max_width / width))


def encode_png(width, height, bgrx):
    """PNG bytes from top-down 32-bit BGRX pixel data."""
    if len(bgrx) != width * height * 4:
        raise ValueError("pixel data does not match the image size")
    rgb = bytearray(width * height * 3)
    rgb[0::3] = bgrx[2::4]
    rgb[1::3] = bgrx[1::4]
    rgb[2::3] = bgrx[0::4]
    stride = width * 3
    raw = b"".join(b"\0" + rgb[row * stride:(row + 1) * stride] for row in range(height))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(raw, 4)) + chunk(b"IEND", b""))


@dataclass(frozen=True)
class Change:
    """How much of a picture differs from another."""

    pixels: int  # how many differ
    total: int
    box: tuple   # (left, top, right, bottom) around them; right and bottom are one past the last


def describe(change):
    """Where and how much a picture changed, in screenshot pixels, for the agent to judge."""
    share = 100 * change.pixels / change.total
    amount = "under 0.1%" if share < 0.1 else f"{share:.1f}%"
    left, top, right, bottom = change.box
    return f"{amount} of the pixels, within x {left}-{right - 1}, y {top}-{bottom - 1}"


def merge(first, second):
    """One Change covering both, either of which may be None."""
    if first is None or second is None:
        return first or second
    boxes = list(zip(first.box, second.box))
    return Change(max(first.pixels, second.pixels), second.total,
                  (min(boxes[0]), min(boxes[1]), max(boxes[2]), max(boxes[3])))


NOTICEABLE_DELTA = 16


def _rows(png):
    """The filtered rows of a PNG made by encode_png: a zero byte, then the RGB pixels, for each."""
    length = struct.unpack_from(">I", png, 33)[0]  # after the signature and the 25-byte header
    return zlib.decompress(png[41:41 + length])


def _unfiltered_rows(png, width, height):
    """Decompress unfiltered 8-bit RGB PNG rows made by encode_png, or None for any other PNG bytes."""
    if len(png) < 45 or png[:8] != b"\x89PNG\r\n\x1a\n" or png[12:16] != b"IHDR":
        return None
    if struct.unpack_from(">IIBBBBB", png, 16) != (width, height, 8, 2, 0, 0, 0):
        return None
    if png[37:41] != b"IDAT":
        return None
    length = struct.unpack_from(">I", png, 33)[0]
    if 41 + length > len(png):
        return None
    try:
        raw = zlib.decompress(png[41:41 + length])
    except zlib.error:
        return None
    stride = 1 + width * 3
    if len(raw) != stride * height or any(raw[0::stride]):
        return None
    return raw


def visual_change(before, after, ignore=(), threshold=NOTICEABLE_DELTA):
    """Share (0 to 100) of sampled pixels outside ignore boxes that changed by >= threshold, or None."""
    if before.png == after.png:
        return 0.0
    width, height = after.width, after.height
    if (before.width, before.height) != (width, height):
        return 100.0
    old = _unfiltered_rows(before.png, width, height)
    new = _unfiltered_rows(after.png, width, height)
    if old is None or new is None:
        return None
    stride = 1 + width * 3
    boxes = [(max(0, l), max(0, t), min(width, r), min(height, b)) for l, t, r, b in ignore]
    boxes = [box for box in boxes if box[0] < box[2] and box[1] < box[3]]
    step = 1 if width * height <= 16384 else 4
    xs = range(0, width, step)
    total = moved = 0
    for y in range(0, height, step):
        row_boxes = [(l, r) for l, t, r, b in boxes if t <= y < b]
        base = y * stride + 1
        if not row_boxes:
            for x in xs:
                i = base + x * 3
                total += 1
                if (abs(old[i] - new[i]) >= threshold
                        or abs(old[i + 1] - new[i + 1]) >= threshold
                        or abs(old[i + 2] - new[i + 2]) >= threshold):
                    moved += 1
        else:
            for x in xs:
                if any(l <= x < r for l, r in row_boxes):
                    continue
                i = base + x * 3
                total += 1
                if (abs(old[i] - new[i]) >= threshold
                        or abs(old[i + 1] - new[i + 1]) >= threshold
                        or abs(old[i + 2] - new[i + 2]) >= threshold):
                    moved += 1
    return 0.0 if not total else 100.0 * moved / total


def difference(before, after, ignore=()):
    """What changed between two frames, or None if they show the same pixels.

    ignore: boxes (left, top, right, bottom), right and bottom one past the last, whose
    pixels are left out, such as a performance overlay. Parts outside the picture are dropped.
    """
    if before.png == after.png:
        return None
    width, height = after.width, after.height
    if (before.width, before.height) != (width, height):
        return Change(width * height, width * height, (0, 0, width, height))
    old, new = _rows(before.png), _rows(after.png)
    stride = 1 + width * 3
    boxes = [(max(0, l), max(0, t), min(width, r), min(height, b)) for l, t, r, b in ignore]
    boxes = [box for box in boxes if box[0] < box[2] and box[1] < box[3]]
    count, left, top, right, bottom = 0, width, height, 0, 0
    for row in range(height):
        start = row * stride + 1
        was, now = old[start:start + width * 3], new[start:start + width * 3]
        for l, t, r, b in boxes:
            if t <= row < b:
                blank = bytes((r - l) * 3)
                was = was[:l * 3] + blank + was[r * 3:]
                now = now[:l * 3] + blank + now[r * 3:]
        if was == now:
            continue
        # Whole rows as integers: a loop over pixels would take most of a second.
        differing = (int.from_bytes(was, "big") ^ int.from_bytes(now, "big")).to_bytes(width * 3, "big")
        merged = 0
        for channel in range(3):
            merged |= int.from_bytes(differing[channel::3], "big")
        marks = merged.to_bytes(width, "big")  # one byte per pixel, zero where it is unchanged
        count += width - marks.count(0)
        left = min(left, width - len(marks.lstrip(b"\0")))
        right = max(right, len(marks.rstrip(b"\0")))
        top, bottom = min(top, row), row + 1
    return Change(count, width * height, (left, top, right, bottom)) if count else None


def corner_radius(dpi, scale):
    """How far in to mask, in screenshot pixels, for a window on a display of this DPI.

    Windows 11 rounds window corners with an 8 pixel radius at 96 DPI.
    """
    radius = math.ceil(8 * dpi / 96 * scale)
    # Downscaling blends neighbouring pixels, so take one more.
    return radius + (1 if scale < 1 else 0)


def blacken_corners(pixels, width, height, radius):
    """Black out, in place, what lies outside the rounded corners of a 32-bit picture.

    Those pixels belong to whatever is behind the game, which the agent must not see.
    """
    radius = min(radius, width // 2, height // 2)
    for row in range(radius):
        for column in range(radius):
            # A pixel short of the radius, to take in the half-covered pixels along the curve.
            if math.hypot(radius - column - 0.5, radius - row - 0.5) <= radius - 1:
                continue
            for x in (column, width - 1 - column):
                for y in (row, height - 1 - row):
                    at = (y * width + x) * 4
                    pixels[at:at + 4] = bytes(4)


def grab(left, top, width, height, max_width=1280, dpi=96):
    """Capture a window's area, downscaled to at most max_width pixels across.

    dpi is that of the display showing it, which sets how round its corners are.
    """
    from . import win32 as api  # here, so that the rest of this module also works off Windows

    if width <= 0 or height <= 0:
        raise JoshuaError("the game window has no visible area")
    out_width, out_height = scaled_size(width, height, max_width)
    screen = api.GetDC(None)
    memory = api.CreateCompatibleDC(screen)
    bitmap = previous = None
    try:
        info = api.BITMAPINFOHEADER(ctypes.sizeof(api.BITMAPINFOHEADER), out_width, -out_height,
                                    1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        bitmap = api.CreateDIBSection(memory, ctypes.byref(info), 0, ctypes.byref(bits), None, 0)
        if not bitmap:
            raise JoshuaError("could not allocate the screenshot bitmap")
        previous = api.SelectObject(memory, bitmap)
        api.SetStretchBltMode(memory, api.HALFTONE)
        api.SetBrushOrgEx(memory, 0, 0, None)
        if not api.StretchBlt(memory, 0, 0, out_width, out_height, screen, left, top, width, height,
                              api.SRCCOPY | api.CAPTUREBLT):
            raise JoshuaError("the screen could not be captured (locked or disconnected desktop?)")
        api.GdiFlush()
        pixels = bytearray(ctypes.string_at(bits, out_width * out_height * 4))
    finally:
        if previous:
            api.SelectObject(memory, previous)
        if bitmap:
            api.DeleteObject(bitmap)
        api.DeleteDC(memory)
        api.ReleaseDC(None, screen)
    blacken_corners(pixels, out_width, out_height, corner_radius(dpi, out_width / width))
    blank = not any(pixels[0::4]) and not any(pixels[1::4]) and not any(pixels[2::4])
    return Frame(encode_png(out_width, out_height, pixels), out_width, out_height, width, height, blank)
