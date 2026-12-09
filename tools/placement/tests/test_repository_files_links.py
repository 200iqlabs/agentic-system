"""`repository_files` when the disk no longer matches git's index — a tracked file that became a link
or changed its content. Run: tools/py -m unittest discover -s tools/placement/tests"""
from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import placement  # noqa: E402
from test_placement import Repo  # noqa: E402


class TrackedFileChangedOnDiskTests(unittest.TestCase):
    """The index still says "a file"; only the disk can tell what the path is now."""

    def setUp(self):
        self.repo = Repo({"kept.md": "x", "dir/inner.md": "x"})
        self.root = self.repo.root
        subprocess.run(["git", "add", "-A"], cwd=self.root, check=True, capture_output=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "start"],
                       cwd=self.root, check=True, capture_output=True)

    def tearDown(self):
        self.repo.close()

    def replace_with_link(self, name: str, target: Path, directory: bool) -> None:
        path = self.root / name
        path.unlink()
        try:
            path.symlink_to(target, target_is_directory=directory)
        except (OSError, NotImplementedError):
            self.skipTest("this station cannot make a symbolic link")

    def test_a_tracked_file_become_a_link_to_a_directory_is_no_file(self):
        self.replace_with_link("kept.md", self.root / "dir", directory=True)
        self.assertNotIn("kept.md", placement.repository_files(self.root))

    def test_a_tracked_file_become_a_broken_link_is_no_file(self):
        self.replace_with_link("kept.md", self.root / "nowhere.md", directory=False)
        self.assertNotIn("kept.md", placement.repository_files(self.root))

    def test_a_tracked_file_changed_in_content_is_a_file(self):
        (self.root / "kept.md").write_text("changed", encoding="utf-8")
        self.assertIn("kept.md", placement.repository_files(self.root))


if __name__ == "__main__":
    unittest.main()
