"""Which game was last paused, and a small picture of its pause screen.

A pause key is usually a toggle, so a session that attaches to a game has to know whether it is
already paused. The one before says so here, in a file beside games.json, since the next may run in
another Joshua process. It is written at every pause, as a session can also end by being killed. The
user may have continued the game in between, so the note only counts while the game still shows the
same picture.
"""

import base64
import json
import os
import sys
import threading
import zlib

from . import config
from .watch import Picture, change

WIDTH = 128       # small enough that every pixel is compared
SAME = 0.1        # share of the picture, 0 to 100. New Vegas: 0.0 while still paused, 79 once continued.
                  # Low, because some games only show a small label; a wrong "no" at least warns the agent.


def path():
    return config.config_path().parent / "left-paused.json"


def write(pid, started, picture):
    """Note that this process is paused, or, without a picture to know it by, that none is."""
    try:
        if picture is None or started is None:
            path().unlink(missing_ok=True)
            return
        target = path()
        temporary = target.with_name(f".{target.stem}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            temporary.write_text(json.dumps({
                "pid": pid, "started": started, "width": picture.width, "height": picture.height,
                "rgb": base64.b64encode(zlib.compress(picture.rgb)).decode("ascii")}), encoding="utf-8")
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
    except OSError as error:  # play must not fail over this
        print(f"joshua: could not note whether the game is paused: {error}", file=sys.stderr)


def read(pid, started):
    """The picture this very process was left paused with, or None."""
    try:
        note = json.loads(path().read_text(encoding="utf-8"))
        if started is None or (note["pid"], note["started"]) != (pid, started):
            return None
        width, height = note["width"], note["height"]
        if (not isinstance(width, int) or isinstance(width, bool)
                or not isinstance(height, int) or isinstance(height, bool)
                or not (1 <= width <= 512 and 1 <= height <= 512)):
            return None
        expected = width * height * 3
        decompressor = zlib.decompressobj()
        rgb = decompressor.decompress(base64.b64decode(note["rgb"]), expected + 1)
        if len(rgb) != expected or not decompressor.eof or decompressor.unconsumed_tail:
            return None
        return Picture(width, height, rgb)
    except (OSError, ValueError, KeyError, TypeError, zlib.error):
        return None


def still_shown(left, now):
    return now is not None and change(left, now) <= SAME
