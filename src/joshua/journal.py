"""A record of each session on disk: every tool call, what it returned, and the pictures.

One folder per session, holding log.jsonl (a line per call) and the PNG files it names. It is for
the user to see afterwards what an agent did and why; nothing in Joshua reads it back, and a
record that cannot be written never gets in the way of play.
"""

import base64
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from . import config

MOST_BYTES = 1_000_000_000  # of all sessions together: the oldest are deleted beyond it
RECENT_SECONDS = 3600       # a session written to this lately may still be going on
LOG = "log.jsonl"
_FOLDER = re.compile(r"\d{8}-\d{6}-[a-z0-9-]+")
_PICTURE = re.compile(r"\d{4,}-\d+\.png")


def from_environment():
    """The journal the user wants: beside games.json, in the folder JOSHUA_LOG names, or none if "off"."""
    chosen = os.environ.get("JOSHUA_LOG", "").strip()
    if chosen.lower() in ("off", "0", "no", "false"):
        return None
    return Journal(Path(chosen) if chosen else config.config_path().parent / "sessions")


class Journal:
    def __init__(self, folder, most_bytes=MOST_BYTES):
        self.folder = Path(folder)
        self.most_bytes = most_bytes
        self.session = None   # the folder of the session being recorded
        self._count = 0
        self._bytes = 0
        self._failing = False  # said once, not at every call, until something is written again

    def record(self, tool, arguments, reply, seconds, game=None):
        """Note one call. A successful start_game opens a session's record and end_session closes it.

        A call that cannot be written is left out, and leaves a gap in the numbers. The record goes on: what
        an agent sends must not be a way to end it.
        """
        worked = not reply.get("isError")
        if tool == "start_game" and worked:
            try:
                self._open(game or "game")
            except Exception as error:
                print(f"joshua: this session is not being recorded: {error}", file=sys.stderr)
        if self.session is None:
            return
        try:
            self._write(tool, arguments, reply, seconds)
            self._failing = False
        except Exception as error:
            if not self._failing:
                print(f"joshua: call {self._count} is missing from this session's record: {error}", file=sys.stderr)
            self._failing = True
        if tool == "end_session" and worked:
            self.session = None

    def _open(self, game):
        self.session = None
        self.folder.mkdir(parents=True, exist_ok=True)
        self._make_room()
        slug = re.sub(r"[^a-z0-9]+", "-", game.lower()).strip("-")[:40] or "game"
        stem = f"{datetime.now():%Y%m%d-%H%M%S}-{slug}"
        for attempt in range(1, 100):
            folder = self.folder / (stem if attempt == 1 else f"{stem}-{attempt}")
            try:
                folder.mkdir()
            except FileExistsError:
                continue
            self.session, self._count, self._bytes, self._failing = folder, 0, 0, False
            return
        raise OSError(f"cannot make a new folder in {self.folder}")

    def _write(self, tool, arguments, reply, seconds):
        self._count += 1
        said, pictures = [], []
        for part in reply.get("content", ()):
            if part.get("type") == "text":
                said.append(part["text"])
            elif part.get("type") == "image":
                data = base64.b64decode(part["data"])
                if self._bytes + len(data) > self.most_bytes:
                    continue  # one endless session must not fill the disk either
                name = f"{self._count:04d}-{len(pictures) + 1}.png"
                (self.session / name).write_bytes(data)
                self._bytes += len(data)
                pictures.append(name)
        entry = {"call": self._count, "time": datetime.now().astimezone().isoformat(timespec="milliseconds"),
                 "seconds": round(seconds, 3), "tool": tool, "arguments": arguments,
                 "error": bool(reply.get("isError")), "text": said, "pictures": pictures}
        # Half a surrogate pair, which JSON can carry and UTF-8 cannot, is the one thing that has to be escaped.
        # Python's escape for it is JSON's too, so the line still reads back as it was sent.
        line = (json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8", "backslashreplace")
        with open(self.session / LOG, "ab") as log:
            log.write(line)

    def _make_room(self):
        """Delete the oldest records until the rest fit. Touches only files this module wrote."""
        sessions = []
        for folder in self.folder.iterdir():
            if not _FOLDER.fullmatch(folder.name) or folder.is_symlink() or not (folder / LOG).is_file():
                continue
            files = [file for file in folder.iterdir() if file.name == LOG or _PICTURE.fullmatch(file.name)]
            sessions.append((folder.name, folder, files, sum(file.stat().st_size for file in files)))
        total = sum(size for *_, size in sessions)
        for _, folder, files, size in sorted(sessions):
            if total <= self.most_bytes:
                return
            if time.time() - (folder / LOG).stat().st_mtime < RECENT_SECONDS:
                continue
            for file in files:
                file.unlink()
            total -= size
            try:
                folder.rmdir()
            except OSError:  # the user keeps something of their own in it
                pass
