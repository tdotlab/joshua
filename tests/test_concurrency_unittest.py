"""Run the concurrency regressions under the project's unittest runner."""
import tempfile
import unittest
from pathlib import Path

from test_zip_storage_network_regressions import (
    test_idle_connections_expire_even_when_dripping_headers,
    test_concurrent_process_appends_preserve_every_entry,
)


class ConcurrencyRegressions(unittest.TestCase):
    def test_idle_connections_expire_even_when_dripping_headers(self):
        test_idle_connections_expire_even_when_dripping_headers()

    def test_concurrent_process_appends_preserve_every_entry(self):
        with tempfile.TemporaryDirectory() as directory:
            test_concurrent_process_appends_preserve_every_entry(Path(directory))
