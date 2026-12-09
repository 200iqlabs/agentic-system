"""Tests for the length standard in the linter — check #34 and the
levels of check #17. Run with `tools/py -m unittest tools/context-lint/test_text_length_lint.py`.

The module's own verdicts (over or under a limit, old or new) are in test_text_length.py; what is
checked here is the wiring: that the linter hands the module the repository, that a variant
changes a level and nothing else, that a repository whose config does not set the standard up is
left as it was, that a settings file or an inventory of old overruns that does not load is one
ERROR, not a clean run, and that a shallow clone gets the findings the full history gives.
"""

import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lint  # noqa: E402
import text_length as T  # noqa: E402

LONG_TASK = "Tytuł zadania, który z pewnością nie mieści się w osiemdziesięciu znakach limitu standardu"   # 90
ROW = "w" * 400


def settings_yaml(variant, baseline):
    return textwrap.dedent(f"""\
        variant: {variant}
        baseline_commit: {baseline}
        limits: {{commit_title: 100, commit_title_max: 200, decision_title: 100, task_title: 80, file_description: 200, status_closed_row: 300}}
        commit_title_guard: 60
        """)


class Wiring(unittest.TestCase):
    @staticmethod
    def forget():
        """Both module objects: the one this test imports and the one the linter loads by path."""
        T.forget()
        lint.text_length_module().forget()

    def setUp(self):
        self.forget()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self._saved_root = lint.REPO_ROOT
        lint.REPO_ROOT = self.root
        self.addCleanup(setattr, lint, "REPO_ROOT", self._saved_root)
        self.git("init", "-q")
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@example.invalid")
        self.git("config", "commit.gpgsign", "false")
        self.write("E/tasks/old.md", f'---\nid: T-1\ntitle: "{LONG_TASK}"\n---\n')
        self.write("E/status.md", self.board(ROW))
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "baseline")
        self.baseline = self.git("rev-parse", "HEAD")
        self.make_inventory()

    def make_inventory(self):
        """What `old-texts generate` writes beside the settings, from the history at the baseline."""
        self.write("tl.yaml", settings_yaml("a", self.baseline))
        settings = T.load_settings(os.path.join(self.root, "tl.yaml"))
        entries = T.generate_old_texts(self.root, settings, T.collect(self.root, settings, catalog_paths=[]))
        self.assertTrue(entries)
        with open(settings.old_texts_path(), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(T.render_old_texts(entries, settings))

    def git(self, *args):
        return subprocess.run(["git", "-C", self.root, "-c", "core.hooksPath=/dev/null", *args],
                              check=True, capture_output=True, text=True).stdout.strip()

    def write(self, rel, text):
        path = os.path.join(self.root, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)

    @staticmethod
    def board(*rows):
        return "# Stan\n\n| Stan | Co |\n|---|---|\n" + "".join(f"| 🟢 | {r} |\n" for r in rows)

    def config(self, variant="a"):
        self.write("tl.yaml", settings_yaml(variant, self.baseline))
        self.forget()
        return {"text_length": "tl.yaml", "thresholds": {"status_row_max_chars": 1000}}

    def lengths(self, variant="a", scope=None):
        findings = []
        lint.check_text_length(self.config(variant), scope, findings)
        return findings

    def rows(self, variant="a"):
        findings = []
        lint.check_status_row_length(os.path.join(self.root, "E"), self.config(variant), findings)
        return findings

    def test_a_config_without_the_standard_is_left_as_it_was(self):
        findings = []
        lint.check_text_length({"thresholds": {}}, None, findings)
        self.assertEqual(findings, [])
        rows = []
        lint.check_status_row_length(os.path.join(self.root, "E"), {"thresholds": {"status_row_max_chars": 1000}}, rows)
        self.assertEqual(rows, [], "400 characters is under the fallback limit of 1000")

    def test_an_old_title_is_one_grouped_warning_under_a_and_a_new_one_is_an_error(self):
        self.write("E/tasks/new.md", f'---\nid: T-2\ntitle: "{LONG_TASK}"\n---\n')
        found = self.lengths("a")
        self.assertEqual(sorted((f.level, f.path) for f in found),
                         [("ERROR", "E/tasks/new.md"), ("WARN", "E")])
        self.assertIn("1 old task titles", [f for f in found if f.level == "WARN"][0].message)

    def test_every_overrun_is_a_warning_under_report_and_an_error_under_b(self):
        self.write("E/tasks/new.md", f'---\nid: T-2\ntitle: "{LONG_TASK}"\n---\n')
        self.assertEqual({f.level for f in self.lengths("report")}, {"WARN"})
        self.assertEqual({f.level for f in self.lengths("b")}, {"ERROR"})
        self.assertEqual(len(self.lengths("b")), 2, "under b the old title is a finding of its own")

    def test_a_run_scoped_to_another_subtree_reports_nothing_of_this_one(self):
        self.write("E/tasks/new.md", f'---\nid: T-2\ntitle: "{LONG_TASK}"\n---\n')
        self.assertEqual(self.lengths("b", scope=os.path.join(self.root, "OTHER")), [])

    def test_a_row_over_the_new_limit_follows_the_variant_and_not_the_old_threshold(self):
        self.assertEqual([f.level for f in self.rows("report")], ["WARN"])
        self.assertEqual([f.level for f in self.rows("a")], ["WARN"], "an old row")
        self.assertEqual([f.level for f in self.rows("b")], ["ERROR"])
        self.write("E/status.md", self.board(ROW, "n" * 400))
        self.assertEqual(sorted(f.level for f in self.rows("a")), ["ERROR", "WARN"])

    def test_a_tail_of_rows_past_the_cap_carries_the_highest_level_in_it(self):
        self.write("E/status.md", self.board(ROW, *[chr(97 + i) * 400 for i in range(8)]))
        found = self.rows("a")
        self.assertEqual(len(found), lint.ROW_LENGTH_FINDINGS_PER_FILE + 1)
        self.assertEqual(found[-1].level, "ERROR")
        self.assertIn("more closed rows", found[-1].message)

    def test_settings_that_do_not_load_are_an_error_and_not_a_clean_run(self):
        self.write("tl.yaml", "variant: off\n")
        self.forget()
        findings = []
        lint.check_text_length({"text_length": "tl.yaml"}, None, findings)
        self.assertEqual([(f.level, f.check) for f in findings], [("ERROR", "text-length")])

    def test_a_missing_inventory_is_reported_once_and_does_not_fabricate_errors(self):
        os.unlink(os.path.join(self.root, T.OLD_TEXTS_FILE))
        self.write("E/tasks/new.md", f'---\nid: T-2\ntitle: "{LONG_TASK}"\n---\n')
        found = self.lengths("a")
        errors = [f for f in found if f.level == "ERROR"]
        self.assertEqual([(f.check, f.path) for f in errors], [("text-length", T.OLD_TEXTS_FILE)])
        self.assertIn("missing", errors[0].message)
        self.assertIn("old-texts generate", errors[0].message)

    def test_an_inventory_of_another_baseline_is_one_error(self):
        self.write("tl.yaml", settings_yaml("a", "0" * 40))
        self.forget()
        findings = []
        lint.check_text_length({"text_length": "tl.yaml"}, None, findings)
        errors = [f for f in findings if f.level == "ERROR"]
        self.assertEqual(len(errors), 1)
        self.assertIn("baseline", errors[0].message)

    def findings_at(self, root):
        """Checks #34 and #17 of the linter, run as if `root` were the repository."""
        saved = lint.REPO_ROOT
        lint.REPO_ROOT = root
        try:
            self.forget()
            cfg = {"text_length": "tl.yaml", "thresholds": {"status_row_max_chars": 1000}}
            found = []
            lint.check_text_length(cfg, None, found)
            lint.check_status_row_length(os.path.join(root, "E"), cfg, found)
            return [(f.level, f.check, f.path, f.message) for f in found]
        finally:
            lint.REPO_ROOT = saved

    def test_a_shallow_clone_gets_the_findings_the_full_history_gives(self):
        """The night run of 11.11.2026: its clone had no history, and two long descriptions it wrote
        passed as old. With the inventory committed beside the settings the clone needs no history."""
        self.write("E/tasks/new.md", f'---\nid: T-2\ntitle: "{LONG_TASK}"\n---\n')
        self.write("E/status.md", self.board(ROW, "n" * 400))
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "after the baseline")
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        clone = os.path.join(os.path.realpath(other.name), "clone")
        subprocess.run(["git", "clone", "-q", "--depth", "1", "file://" + self.root, clone], check=True, capture_output=True)
        self.assertIsNotNone(T.Baseline(clone, self.baseline).error, "the clone must not see the baseline")
        full = self.findings_at(self.root)
        self.assertEqual(sorted((level, check, path) for level, check, path, _ in full),
                         [("ERROR", "status-row-length", "E/status.md"), ("ERROR", "text-length", "E/tasks/new.md"),
                          ("WARN", "status-row-length", "E/status.md"), ("WARN", "text-length", "E")])
        self.assertEqual(self.findings_at(clone), full)


if __name__ == "__main__":
    unittest.main()
