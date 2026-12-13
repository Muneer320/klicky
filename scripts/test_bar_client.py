#!/usr/bin/env python3
"""Checks that bar-client commands release their pipe readers and keep successful helpers."""
from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("bar_client", ROOT / "packaging/bar_client.py")
bar = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bar)

# The leader prints and exits, but a descendant keeps the inherited stdout open.
# The descendant lives far longer than the test, so retained readers are observed
# deterministically; the fix must stop the command group instead of waiting for it.
LONG_DESCENDANT = "import time; time.sleep(30)"
STDOUT_LEADER = (
    "import subprocess,sys; subprocess.Popen([sys.executable,'-c',"
    f"{LONG_DESCENDANT!r}],stdin=subprocess.DEVNULL,"
    "stderr=subprocess.DEVNULL); print('ready',flush=True)"
)
# The descendant inherits stderr but not stdout, so only the diagnostic reader is held.
STDERR_LEADER = (
    "import subprocess,sys; subprocess.Popen([sys.executable,'-c',"
    f"{LONG_DESCENDANT!r}],stdin=subprocess.DEVNULL,"
    "stdout=subprocess.DEVNULL); print('ready',flush=True)"
)


@unittest.skipUnless(os.name == "posix", "descendant cleanup uses POSIX process groups")
class TimeoutCleanupTest(unittest.TestCase):
    def assert_readers_released(self, leader, diagnostics=False):
        before = threading.active_count()
        for _ in range(5):
            with self.assertRaises(bar.Unavailable):
                bar.run([sys.executable, "-c", leader], [], timeout=0.15, diagnostics=diagnostics)
        after = threading.active_count()
        self.assertEqual(before, after, f"retained {after - before} pipe reader thread(s)")

    def test_timed_out_calls_release_stdout_readers(self):
        self.assert_readers_released(STDOUT_LEADER)

    def test_timed_out_calls_release_stderr_readers(self):
        self.assert_readers_released(STDERR_LEADER, diagnostics=True)

    def test_successful_command_keeps_helper_running(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "helper-finished"
            helper = (
                "import time,pathlib,sys; time.sleep(1); "
                "pathlib.Path(sys.argv[1]).write_text('done')"
            )
            leader = (
                "import subprocess,sys; subprocess.Popen([sys.executable,'-c',"
                f"{helper!r},sys.argv[1]],stdin=subprocess.DEVNULL,"
                "stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL); print('ok',flush=True)"
            )
            output = bar.run([sys.executable, "-c", leader, str(marker)], [], timeout=5)
            self.assertEqual(output.strip(), b"ok")
            deadline = time.monotonic() + 5
            while not marker.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(marker.exists(), "successful command's helper was killed")


if __name__ == "__main__":
    unittest.main()
