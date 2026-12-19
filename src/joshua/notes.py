"""What players want to remember about a game between sessions: one short text file per game.

Kept beside games.json, where the user can read, edit or delete it.
"""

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


def write(game, text):
    """Replace the notes; empty text removes them."""
    text = "".join(ch for ch in text if ch in "\n\t" or ch.isprintable()).strip()
    if len(text) > MAX_CHARACTERS:
        raise JoshuaError(f"notes may be at most {MAX_CHARACTERS} characters; these are {len(text)}. Keep only"
                          " what the next player needs")
    file = path(game)
    try:
        if not text:
            file.unlink(missing_ok=True)
            return
        file.parent.mkdir(exist_ok=True)
        fresh = file.with_suffix(".new")
        fresh.write_text(text + "\n", encoding="utf-8")
        fresh.replace(file)  # a failed write leaves the old notes whole
    except OSError as error:
        raise JoshuaError(f"the notes could not be saved: {error}") from None
