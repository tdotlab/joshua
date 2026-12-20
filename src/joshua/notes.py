"""What players want to remember about a game between sessions: one short text file per game.

Kept beside games.json, where the user can read, edit or delete it.
"""

from contextlib import contextmanager
from datetime import date
import errno
import os
import tempfile
import time

if os.name == "nt":
    import msvcrt
else:
    import fcntl

from . import JoshuaError, config

MAX_CHARACTERS = 3000


def path(game):
    return config.config_path().parent / "notes" / f"{config.file_name(game)}.md"


def read(game):
    """The notes, or "" if there are none that can be read."""
    try:
        return path(game).read_text(encoding="utf-8", errors="replace").strip()[:MAX_CHARACTERS]
    except OSError:
        return ""


@contextmanager
def _write_lock(file):
    # Keep the lock file permanently: removing it would let waiters lock different inodes.
    file.parent.mkdir(parents=True, exist_ok=True)
    with open(file.with_suffix(".lock"), "a+b") as lock:
        if os.name == "nt":
            while True:
                try:
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as error:
                    if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                        raise
                    time.sleep(0.02)
        else:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def write(game, text, mode="replace"):
    """Replace or append to the notes; empty text in replace mode removes them."""
    if mode not in ("replace", "append"):
        raise JoshuaError("mode must be 'replace' or 'append'")
    text = "".join(ch for ch in text if ch in "\n\t" or ch.isprintable()).strip()
    if mode == "append" and not text:
        return "unchanged"
    file = path(game)
    try:
        with _write_lock(file):
            _write_locked(game, file, text, mode)
    except OSError as error:
        raise JoshuaError(f"the notes could not be saved: {error}") from None
    return "appended" if mode == "append" else ("saved" if text else "removed")


def _write_locked(game, file, text, mode):
    if mode == "append":
        if not text:
            return
        try:
            existing = file.read_text(encoding="utf-8", errors="replace").strip()
        except FileNotFoundError:
            existing = ""
        stamped = f"[{date.today().isoformat()}] {text}"
        text = f"{existing}\n\n{stamped}" if existing else stamped
    if len(text) > MAX_CHARACTERS:
        raise JoshuaError(f"notes may be at most {MAX_CHARACTERS} characters; these are {len(text)}. Keep only"
                          " what the next player needs")
    file = path(game)
    try:
        if not text:
            file.with_suffix(".md.bak").unlink(missing_ok=True)
            file.unlink(missing_ok=True)
            return
        file.parent.mkdir(parents=True, exist_ok=True)
        if file.exists() and mode == "replace":
            try:
                file.with_suffix(".md.bak").write_bytes(file.read_bytes())
            except OSError:
                pass
        fd, fresh_name = tempfile.mkstemp(prefix=file.stem + "-", suffix=".new", dir=file.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fresh:
                fresh.write(text + "\n")
            os.replace(fresh_name, file)  # a failed write leaves the old notes whole
        finally:
            if os.path.exists(fresh_name):
                os.unlink(fresh_name)
    except OSError as error:
        raise JoshuaError(f"the notes could not be saved: {error}") from None
