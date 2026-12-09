"""Tests for validate.py --staged when a commit deletes a store or its archive —
run: tools/py -m unittest tools/rules/test_validate_staged_deletions.py

A deletion stages no content, so the pre-commit check used to see nothing and pass: an archive deleted alone left
the successors in its store naming rules nowhere, a store deleted alone left its archive with no store beside it.
The file a deletion leaves behind is judged as the index holds it (example-department-7128, Codex review of PR 112).
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_validate import RepoCase, archive, record, store  # noqa: E402

ENDED = "    state: withdrawn\n    counter: 1\n    withdrawn_on: 2026-11-18\n    replaced_by: [regula-0]\n"


class StagedDeletionTest(RepoCase):
    def setUp(self):
        super().setUp()
        self.write("rules.yaml", store("foundation", "unsettled").replace(            # regula-0 succeeds regula-9
            "    counter: 1\n", "    counter: 1\n    replaces: [regula-9]\n", 1))
        self.write("rules.archive.yaml", archive("foundation", record(9, ending=ENDED)))
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "base")

    def staged(self, code: int) -> str:
        result = self.run_tool("validate.py", "--staged")
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout

    def test_the_home_as_it_stands_passes(self):
        self.write("rules.archive.yaml", archive("foundation", record(9, ending=ENDED), record(8)))
        self.git("add", "rules.archive.yaml")
        self.assertIn("result: 0 error(s)", self.staged(0))

    def test_an_archive_deleted_alone_leaves_the_successor_naming_a_rule_nowhere(self):
        self.git("rm", "-q", "--cached", "rules.archive.yaml")
        out = self.staged(1)
        self.assertIn("ERROR   rules.yaml: rule `regula-0`: `replaces` names `regula-9`, which is not a rule of this "
                      "store", out)

    def test_a_store_deleted_alone_leaves_its_archive_with_no_store_beside_it(self):
        self.git("rm", "-q", "--cached", "rules.yaml")
        out = self.staged(1)
        self.assertIn("rules.archive.yaml  archive with no store beside it", out)
        self.assertIn("no store `rules.yaml` lies beside it", out)

    def test_a_store_renamed_away_leaves_its_archive_with_no_store_beside_it(self):
        self.git("mv", "rules.yaml", "inne.yaml")
        out = self.staged(1)
        self.assertIn("no store `rules.yaml` lies beside it", out)

    def test_a_home_deleted_whole_says_nothing(self):
        self.git("rm", "-q", "--cached", "rules.yaml", "rules.archive.yaml")
        self.staged(0)


if __name__ == "__main__":
    unittest.main()
