"""Tests: the values written in the rule store here that the update's merge overwrites or drops are kept in a backup
file before the merged store is written — one file per run, none when nothing is overwritten, nothing in a plan.

    tools/py -m unittest tools/template-update/test_rule_backup.py
"""
import contextlib
import datetime as dt
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rule_backup  # noqa: E402
import test_update as base  # noqa: E402
import update  # noqa: E402

A, B = ("a", "Rule a.", 1, "From a."), ("b", "Rule b.", 2, "From b.")


def with_last(text: str, rid: str, last: str) -> str:
    """`source_signal.last` added to the rule `rid`, as the counter tool writes it."""
    marker = f"  - id: {rid}\n"
    head, tail = text.split(marker, 1)
    at = tail.index("    home: foundation\n")
    return head + marker + tail[:at] + f'      last: "{last}"\n' + tail[at:]


def merged(base_text, ours, theirs):
    return update.merge_rule_store(base_text, ours, theirs)[0]


class OverwrittenTest(unittest.TestCase):
    def kept(self, base_text, ours, theirs):
        return rule_backup.overwritten(base_text, ours, theirs, merged(base_text, ours, theirs))

    def test_the_last_occurrence_of_a_signal_is_kept_and_the_carried_counter_is_not(self):
        start = base.store(A, B)
        ours = with_last(base.store(("a", "Rule a.", 2, "From a."), B), "a", "Again on 1.12.")
        theirs = base.store(("a", "Rule a, sharper.", 1, "From a."), B)
        found = self.kept(start, ours, theirs)
        self.assertEqual(found, [{"store": "rules.yaml", "rule": "a", "field": "source_signal.last",
                                  "before": "Again on 1.12.", "after": None}])

    def test_a_state_set_here_and_a_dropped_rule_changed_here_are_kept(self):
        start = base.store(A, B)
        ours = base.store(A, ("b", "Rule b.", 3, "From b.")).replace("state: accepted\n    counter: 1",
                                                                     "state: withdrawn\n    counter: 1")
        theirs = base.store(("a", "Rule a.", 1, "From a."))
        found = {(f["rule"], f["field"]): (f["before"], f["after"]) for f in self.kept(start, ours, theirs)}
        self.assertEqual(found, {("a", "state"): ("withdrawn", "accepted"), ("b", "counter"): (3, None)})

    def test_an_appended_source_and_an_own_rule_are_carried_so_nothing_is_kept(self):
        start = base.store(A, B)
        ours = base.store(("a", "Rule a.", 2, "From a. Again."), B, ("mine", "Mine.", 1, "Mine."))
        theirs = base.store(("a", "Rule a, new.", 1, "From a."), B)
        self.assertEqual(self.kept(start, ours, theirs), [])

    def test_a_value_the_release_changed_and_nobody_touched_here_is_not_kept(self):
        start = base.store(A, B)
        theirs = base.store(A, ("b", "Rule b, new.", 2, "From b, new."))
        self.assertEqual(self.kept(start, start, theirs), [])

    def test_without_the_previous_release_every_difference_not_carried_is_kept(self):
        ours = with_last(base.store(("a", "Rule a, mine.", 5, "From a."), B), "a", "Here.")
        theirs = base.store(A, B)
        found = {(f["rule"], f["field"]) for f in self.kept(None, ours, theirs)}
        self.assertEqual(found, {("a", "content"), ("a", "source_signal.last")})

    def test_a_header_key_set_here_is_kept_and_the_date_is_not(self):
        start = base.store(A, B)
        ours = base.store(A, B, updated="2026-10-21").replace("home: foundation\nc", "home: here\nc")
        theirs = base.store(A, B, ("c", "Rule c.", 1, "From c."), updated="2026-10-22")
        found = self.kept(start, ours, theirs)
        self.assertEqual([(f["rule"], f["field"], f["before"], f["after"]) for f in found],
                         [(None, "home", "here", "foundation")])


class WriteTest(unittest.TestCase):
    def test_one_file_per_run_with_every_value_and_none_when_nothing_is_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertIsNone(rule_backup.write(root, []))
            self.assertFalse((root / rule_backup.FOLDER).exists())
            when = dt.datetime(2026, 12, 7, 10, 19, 0, tzinfo=dt.timezone.utc)
            entry = {"store": "rules.yaml", "rule": "a", "field": "state", "before": "withdrawn", "after": "accepted"}
            first = rule_backup.write(root, [entry], when)
            second = rule_backup.write(root, [entry], when)
            self.assertEqual(first.name, "2026-12-07-101900.yaml")
            self.assertEqual(second.name, "2026-12-07-101900-2.yaml")
            data = yaml.safe_load(first.read_text(encoding="utf-8"))
            self.assertEqual(data["schema"], rule_backup.SCHEMA)
            self.assertEqual(data["run"], "2026-12-07T10:19:00+00:00")
            self.assertEqual(data["values"], [entry])
            self.assertIn(".foundation/rule-store-backups/2026-12-07-101900.yaml",
                          rule_backup.summary(root, first, [entry]))


class UpdateKeepsTest(unittest.TestCase):
    tearDown = base.UpdateTest.tearDown
    make_repo, write, read, commit = (base.UpdateTest.make_repo, base.UpdateTest.write, base.UpdateTest.read,
                                      base.UpdateTest.commit)
    run_update, assert_line = base.UpdateTest.run_update, base.UpdateTest.assert_line

    def setUp(self):
        base.FoundationTest.setUp(self)
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.commit(self.kb, "installed")

    def backups(self):
        folder = self.kb / rule_backup.FOLDER
        return sorted(folder.iterdir()) if folder.is_dir() else []

    def test_the_plan_counts_the_values_and_apply_keeps_them_before_writing_the_store(self):
        self.commit(self.kb, "signal", {"rules.yaml": with_last(base.store(("a", "Rule a.", 2, "From a."), B),
                                                                "a", "Again on 1.12.")})
        self.commit(self.tpl, "release 2", {"rules.yaml": base.store(("a", "Rule a, sharper.", 1, "From a."), B)})
        code, out = self.run_update()
        self.assertEqual(code, 0, out)
        self.assertIn("1 value set here is overwritten", self.assert_line(out, "MERGE", "rules.yaml"))
        self.assertEqual(self.backups(), [])
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        [kept] = self.backups()
        self.assertIn(f"1 value of the rule store that the merge overwrote was kept in {rule_backup.FOLDER}/", out)
        values = yaml.safe_load(kept.read_text(encoding="utf-8"))["values"]
        self.assertEqual([(v["rule"], v["field"], v["before"]) for v in values],
                         [("a", "source_signal.last", "Again on 1.12.")])
        self.assertNotIn("last", yaml.safe_load(self.read("rules.yaml"))["rules"][0]["source_signal"])
        # The backup is no file of the template's: the next plan does not name it.
        self.commit(self.kb, "update 2")
        code, out = self.run_update()
        self.assertNotIn(rule_backup.FOLDER, out)

    def test_a_rollback_takes_the_backup_away_with_the_update(self):
        # `--apply` writes the backup after it opens the restore point; the point still names it, as a file the update
        # left uncommitted, so the rollback drops it and gives back the store the backup was made from.
        base.git(self.kb, "config", "core.autocrlf", "false")
        self.commit(self.kb, "signal", {"rules.yaml": with_last(base.store(("a", "Rule a.", 2, "From a."), B),
                                                                "a", "Again on 1.12.")})
        self.commit(self.tpl, "release 2", {"rules.yaml": base.store(("a", "Rule a, sharper.", 1, "From a."), B)})
        before = self.read("rules.yaml")
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        [kept] = self.backups()
        rel = kept.relative_to(self.kb).as_posix()
        self.assertIn(rel, update.read_restore_points(self.kb)[-1]["written"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = update.main(["--target", str(self.kb), "--rollback", "--apply"])
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn(f"DROP    {rel}", out.getvalue())
        self.assertEqual(self.backups(), [])
        self.assertEqual(self.read("rules.yaml"), before)
        self.assertEqual(base.git(self.kb, "status", "--porcelain", "--untracked-files=all").strip(), "")

    def test_a_merge_that_carries_everything_writes_no_backup(self):
        self.commit(self.kb, "counter", {"rules.yaml": base.store(("a", "Rule a.", 3, "From a. Again."), B)})
        self.commit(self.tpl, "release 2", {"rules.yaml": base.store(A, ("b", "Rule b, new.", 2, "From b."))})
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.backups(), [])
        self.assertNotIn("overwrote", out)


if __name__ == "__main__":
    unittest.main()
