"""Screenshots of a screen region, encoded as PNG with the standard library."""

import ctypes
import math
import struct
import zlib
from dataclasses import dataclass, field

from . import JoshuaError

MAX_DETAIL_WIDTH = 3840  # 33 MB of pixels


@dataclass(frozen=True)
class Frame:
    png: bytes
    width: int          # size of the image handed to the agent
    height: int
    source_width: int   # size of the area on screen
    source_height: int
    blank: bool         # every pixel black, which usually means capture failed
    # (width, height, BGRX) at full size, if the image was scaled down. Kept in memory only, to enlarge parts of.
    detail: tuple | None = field(default=None, repr=False, compare=False)


def scaled_size(width, height, max_width):
    if width <= max_width:
        return width, height
    return max_width, max(1, round(height * max_width / width))


def _rgb(bgrx):
    rgb = bytearray(len(bgrx) // 4 * 3)
    rgb[0::3] = bgrx[2::4]
    rgb[1::3] = bgrx[1::4]
    rgb[2::3] = bgrx[0::4]
    return rgb


def encode_rgb(width, height, rgb):
    """PNG bytes from top-down 24-bit RGB pixel data."""
    if len(rgb) != width * height * 3:
        raise ValueError("pixel data does not match the image size")
    stride = width * 3
    raw = b"".join(b"\0" + rgb[row * stride:(row + 1) * stride] for row in range(height))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(raw, 4)) + chunk(b"IEND", b""))


def encode_png(width, height, bgrx):
    """PNG bytes from top-down 32-bit BGRX pixel data."""
    if len(bgrx) != width * height * 4:
        raise ValueError("pixel data does not match the image size")
    return encode_rgb(width, height, _rgb(bgrx))


def _average(a, b):
    """The mean of each pair of bytes, all at once as one long number."""
    size = len(a)
    a, b = int.from_bytes(a, "big"), int.from_bytes(b, "big")
    return ((a & b) + (((a ^ b) & int.from_bytes(b"\xfe" * size, "big")) >> 1)).to_bytes(size, "big")


def _double(width, height, rgb):
    """Twice as wide and high, with the pixels in between blended."""
    stride = width * 3
    following = bytearray(rgb[3:] + rgb[-3:])
    for channel in range(3):  # the last pixel of a row has none after it
        following[stride - 3 + channel::stride] = rgb[stride - 3 + channel::stride]
    between = _average(rgb, following)
    wide = bytearray(2 * len(rgb))
    for channel in range(3):
        wide[channel::6] = rgb[channel::3]
        wide[channel + 3::6] = between[channel::3]
    wide = bytes(wide)
    stride *= 2
    below = _average(wide, wide[stride:] + wide[-stride:])
    rows = []
    for at in range(0, len(wide), stride):
        rows += (wide[at:at + stride], below[at:at + stride])
    return 2 * width, 2 * height, b"".join(rows)


def enlarge(frame, region, most=(1280, 960)):
    """Part of a frame, (left, top, right, bottom) in its pixels with the ends left out, as large as fits in most.

    It is cut from the full-size picture if there is one. Returns a Frame, or None if it cannot be read.
    """
    if frame.detail:
        width, height, pixels = frame.detail
        size = 4
    else:
        width, height, size = frame.width, frame.height, 3
        raw = _unfiltered_rows(frame.png, width, height)
        if raw is not None:
            stride = 1 + width * 3
            pixels = b"".join(raw[at + 1:at + stride] for at in range(0, len(raw), stride))
        else:
            decoded = decode_png_rgb(frame.png)
            if not decoded:
                return None
            pixels = decoded[2]
    left, right = (round(x * width / frame.width) for x in region[0::2])
    top, bottom = (round(y * height / frame.height) for y in region[1::2])
    cut = b"".join(pixels[(y * width + left) * size:(y * width + right) * size] for y in range(top, bottom))
    wide, high, rgb = right - left, bottom - top, bytes(_rgb(cut)) if size == 4 else cut
    while 2 * wide <= most[0] and 2 * high <= most[1]:
        wide, high, rgb = _double(wide, high, rgb)
    return Frame(encode_rgb(wide, high, rgb), wide, high, right - left, bottom - top, False)


def join(pictures, gap=4):
    """(width, height, rgb) pictures of one height, side by side with white between them."""
    height = pictures[0][1]
    between = b"\xff" * (gap * 3)
    rows = []
    for row in range(height):
        rows.append(between.join(bytes(rgb[row * width * 3:(row + 1) * width * 3]) for width, _, rgb in pictures))
    return sum(width for width, _, _ in pictures) + gap * (len(pictures) - 1), height, b"".join(rows)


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


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    return a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)


def decode_png_rgb(png):
    """Decode an 8-bit non-interlaced RGB/RGBA PNG into (width, height, rgb_bytes), or None."""
    if len(png) < 33 or png[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    pos, width, height, channels, idat = 8, None, None, None, []
    while pos + 12 <= len(png):
        length = struct.unpack_from(">I", png, pos)[0]
        kind = png[pos + 4:pos + 8]
        end = pos + 8 + length
        if end + 4 > len(png):
            return None
        chunk = png[pos + 8:end]
        pos = end + 4
        if kind == b"IHDR":
            if length != 13:
                return None
            w, h, depth, color_type, comp, filt, interlace = struct.unpack(">IIBBBBB", chunk)
            if w <= 0 or h <= 0 or depth != 8 or color_type not in (2, 6) or (comp, filt, interlace) != (0, 0, 0):
                return None
            width, height, channels = w, h, 3 if color_type == 2 else 4
        elif kind == b"IDAT":
            idat.append(chunk)
        elif kind == b"IEND":
            break
    if not width or not idat:
        return None
    try:
        raw = zlib.decompress(b"".join(idat))
    except zlib.error:
        return None
    stride = width * channels
    if len(raw) != (1 + stride) * height:
        return None
    rgba = bytearray(height * stride)
    prev = bytes(stride)
    cursor = 0
    for y in range(height):
        ftype = raw[cursor]
        cursor += 1
        row = bytearray(raw[cursor:cursor + stride])
        cursor += stride
        if ftype == 0:
            pass
        elif ftype == 1:
            for i in range(channels, stride):
                row[i] = (row[i] + row[i - channels]) & 255
        elif ftype == 2:
            for i in range(stride):
                row[i] = (row[i] + prev[i]) & 255
        elif ftype == 3:
            for i in range(channels):
                row[i] = (row[i] + (prev[i] >> 1)) & 255
            for i in range(channels, stride):
                row[i] = (row[i] + ((row[i - channels] + prev[i]) >> 1)) & 255
        elif ftype == 4:
            for i in range(channels):
                row[i] = (row[i] + prev[i]) & 255
            for i in range(channels, stride):
                row[i] = (row[i] + _paeth(row[i - channels], prev[i], prev[i - channels])) & 255
        else:
            return None
        rgba[y * stride:(y + 1) * stride] = row
        prev = row
    if channels == 3:
        return width, height, bytes(rgba)
    rgb = bytearray(width * height * 3)
    rgb[0::3], rgb[1::3], rgb[2::3] = rgba[0::4], rgba[1::4], rgba[2::4]
    return width, height, bytes(rgb)


def _norm_boxes(ignore, width, height):
    boxes = [(max(0, l), max(0, t), min(width, r), min(height, b)) for l, t, r, b in ignore]
    return [box for box in boxes if box[0] < box[2] and box[1] < box[3]]


def _scan_rgb_change(old, new, width, height, row_stride, row_offset, boxes, threshold):
    step = 1 if width * height <= 16384 else 4
    xs = range(0, width, step)
    row_count = len(xs)
    total = moved = 0
    for y in range(0, height, step):
        row_boxes = [(l, r) for l, t, r, b in boxes if t <= y < b]
        base = y * row_stride + row_offset
        if not row_boxes and old[base:base + width * 3] == new[base:base + width * 3]:
            total += row_count
            continue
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


def rgb_visual_change(old_rgb, new_rgb, width, height, ignore=(), threshold=NOTICEABLE_DELTA):
    """Share (0 to 100) of sampled RGB pixels outside ignore boxes that changed by >= threshold."""
    if old_rgb == new_rgb:
        return 0.0
    boxes = _norm_boxes(ignore, width, height)
    return _scan_rgb_change(old_rgb, new_rgb, width, height, width * 3, 0, boxes, threshold)


def visual_change(before, after, ignore=(), threshold=NOTICEABLE_DELTA):
    """Share (0 to 100) of sampled pixels outside ignore boxes that changed by >= threshold, or None."""
    if before.png == after.png:
        return 0.0
    width, height = after.width, after.height
    if (before.width, before.height) != (width, height):
        return 100.0
    boxes = _norm_boxes(ignore, width, height)
    old = _unfiltered_rows(before.png, width, height)
    new = _unfiltered_rows(after.png, width, height)
    if old is not None and new is not None:
        return _scan_rgb_change(old, new, width, height, 1 + width * 3, 1, boxes, threshold)
    if width * height <= 32768:
        dec_old = decode_png_rgb(before.png)
        dec_new = decode_png_rgb(after.png)
        if dec_old and dec_new and dec_old[:2] == (width, height) and dec_new[:2] == (width, height):
            return rgb_visual_change(dec_old[2], dec_new[2], width, height, boxes, threshold)
    return None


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


def grab_pixels(left, top, width, height, max_width=1280, dpi=96):
    """Capture a window's area, downscaled to at most max_width pixels across: (width, height, BGRX).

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
    return out_width, out_height, pixels


def grab_rgb(left, top, width, height, max_width, dpi=96):
    """Like grab_pixels, as (width, height, RGB)."""
    out_width, out_height, pixels = grab_pixels(left, top, width, height, max_width, dpi)
    return out_width, out_height, bytes(_rgb(pixels))


def grab(left, top, width, height, max_width=1280, dpi=96, detail=False):
    """Like grab_pixels, as a Frame. With detail, it also keeps the full-size picture if that is larger."""
    out_width, out_height, pixels = grab_pixels(left, top, width, height, max_width, dpi)
    blank = not any(pixels[0::4]) and not any(pixels[1::4]) and not any(pixels[2::4])
    full = None
    if detail and out_width < width <= MAX_DETAIL_WIDTH and not blank:
        full = grab_pixels(left, top, width, height, width, dpi)
    return Frame(encode_png(out_width, out_height, pixels), out_width, out_height, width, height, blank, full)
