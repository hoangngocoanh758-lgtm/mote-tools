"""Tests for the review snapshot helper."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "review-snapshot.sh"


class TestReviewSnapshot(unittest.TestCase):
    def test_script_exists_and_is_executable(self):
        self.assertTrue(SCRIPT.exists(), "review-snapshot.sh is missing")
        self.assertTrue(os.access(SCRIPT, os.X_OK), "review-snapshot.sh is not executable")

    def test_snapshot_exports_committed_tree(self):
        if not (REPO / ".git").exists():
            self.skipTest("not a git repository")
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, "snapshot")
            result = subprocess.run(
                ["bash", str(SCRIPT), dest],
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(os.path.isdir(dest))
            self.assertTrue(os.path.exists(os.path.join(dest, "README.md")))
            self.assertTrue(os.path.isdir(os.path.join(dest, "src", "mote_tools")))
            # The snapshot must not contain a git directory: it is a plain
            # export, so nothing in it can change under the reviewer.
            self.assertFalse(os.path.exists(os.path.join(dest, ".git")))

    def test_snapshot_records_revision(self):
        if not (REPO / ".git").exists():
            self.skipTest("not a git repository")
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, "snapshot")
            subprocess.run(
                ["bash", str(SCRIPT), dest],
                capture_output=True,
                text=True,
                timeout=120,
            )
            marker = Path(dest) / ".review-snapshot"
            self.assertTrue(marker.exists())
            content = marker.read_text()
            self.assertIn("revision:", content)
            self.assertIn("created:", content)

    def test_snapshot_is_writable_independently(self):
        """A reviewer can edit the snapshot without touching the real repo."""
        if not (REPO / ".git").exists():
            self.skipTest("not a git repository")
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, "snapshot")
            subprocess.run(
                ["bash", str(SCRIPT), dest],
                capture_output=True,
                text=True,
                timeout=120,
            )
            target = Path(dest) / "README.md"
            target.write_text("scratch\n", encoding="utf-8")
            self.assertEqual(target.read_text(encoding="utf-8"), "scratch\n")
            # The real README must be untouched.
            real = (REPO / "README.md").read_text(encoding="utf-8")
            self.assertNotEqual(real, "scratch\n")


if __name__ == "__main__":
    unittest.main(verbosity=2)
