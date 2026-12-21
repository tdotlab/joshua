"""Notes safety regressions, confined to disposable files."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest import mock

import support  # noqa: F401  (the import path)
from joshua import JoshuaError, config, notes, server


class NotesSafetyTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        patcher = mock.patch.object(config, "config_path", return_value=Path(self.temp.name) / "games.json")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.game = config.Game("toy", Path("toy.exe"))

    def test_append_read_error_preserves_existing_notes(self):
        notes.write(self.game, "original")
        file = notes.path(self.game)
        before = file.read_bytes()
        original_read_text = Path.read_text

        def fail_read(path, *args, **kwargs):
            if path == file:
                raise PermissionError("injected read failure")
            return original_read_text(path, *args, **kwargs)

        with mock.patch.object(Path, "read_text", fail_read):
            with self.assertRaisesRegex(JoshuaError, "could not be saved"):
                notes.write(self.game, "new", mode="append")
        self.assertEqual(file.read_bytes(), before)

    def test_empty_replace_deletes_backup_and_current(self):
        notes.write(self.game, "first")
        notes.write(self.game, "second")
        file = notes.path(self.game)
        backup = file.with_suffix(".md.bak")
        self.assertEqual(backup.read_text().strip(), "first")
        notes.write(self.game, "")
        self.assertFalse(file.exists())
        self.assertFalse(backup.exists())

    def test_empty_append_reports_no_change(self):
        notes.write(self.game, "keep")
        app = server.Server()
        with mock.patch.object(app, "_require_session", return_value=mock.Mock(game=self.game)):
            result = app.tool_save_notes(" \x1b ", mode="append")
        self.assertIn("unchanged", result[0]["text"].lower())
        self.assertEqual(notes.read(self.game), "keep")

    def test_backup_delete_error_preserves_current(self):
        notes.write(self.game, "first")
        notes.write(self.game, "second")
        file = notes.path(self.game)
        backup = file.with_suffix(".md.bak")
        before = file.read_bytes()
        original_unlink = Path.unlink

        def fail_backup(path, *args, **kwargs):
            if path == backup:
                raise PermissionError("injected delete failure")
            return original_unlink(path, *args, **kwargs)

        with mock.patch.object(Path, "unlink", fail_backup):
            with self.assertRaises(JoshuaError):
                notes.write(self.game, "")
        self.assertEqual(file.read_bytes(), before)
        self.assertTrue(backup.exists())

    def test_append_overlong_existing_file_does_not_truncate_it(self):
        file = notes.path(self.game)
        file.parent.mkdir(parents=True)
        original = "x" * (notes.MAX_CHARACTERS + 1)
        file.write_text(original, encoding="utf-8")
        with self.assertRaises(JoshuaError):
            notes.write(self.game, "new", mode="append")
        self.assertEqual(file.read_text(encoding="utf-8"), original)

    def test_replace_error_preserves_current(self):
        notes.write(self.game, "keep")
        file = notes.path(self.game)
        before = file.read_bytes()
        with mock.patch.object(notes.os, "replace", side_effect=OSError("injected replacement failure")):
            with self.assertRaises(JoshuaError):
                notes.write(self.game, "new")
        self.assertEqual(file.read_bytes(), before)

    def test_empty_sanitized_replace_reports_removed(self):
        notes.write(self.game, "keep")
        app = server.Server()
        with mock.patch.object(app, "_require_session", return_value=mock.Mock(game=self.game)):
            result = app.tool_save_notes("\x1b")
        self.assertIn("removed", result[0]["text"].lower())
        self.assertFalse(notes.path(self.game).exists())
