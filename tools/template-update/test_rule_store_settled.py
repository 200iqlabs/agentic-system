"""Tests: a rule of the client's own in the foundation's rule store, or a counter raised there, is merged once — the
plan after that update has nothing to write.

    tools/py -m unittest tools/template-update/test_rule_store_settled.py
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_update as base  # noqa: E402
import update  # noqa: E402

A, B = ("a", "Rule a.", 1, "From a."), ("b", "Rule b.", 2, "From b.")
MINE = ("mine", "My rule.", 1, "Mine.")


class RuleStoreSettledTest(unittest.TestCase):
    tearDown = base.UpdateTest.tearDown
    make_repo, write, read, commit = (base.UpdateTest.make_repo, base.UpdateTest.write, base.UpdateTest.read,
                                      base.UpdateTest.commit)
    run_update, assert_line, assert_no_line = (base.UpdateTest.run_update, base.UpdateTest.assert_line,
                                               base.UpdateTest.assert_no_line)

    def setUp(self):
        base.FoundationTest.setUp(self)
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.commit(self.kb, "installed")

    def assert_nothing_to_write(self, out):
        for action in update.WRITES:
            self.assertEqual([], [ln for ln in base.lines_with(out, action) if "rules.yaml" in ln], out)

    def test_an_own_rule_is_merged_by_one_update_and_the_next_plan_writes_nothing(self):
        self.commit(self.kb, "own rule", {"rules.yaml": base.store(A, B, MINE)})
        self.commit(self.tpl, "release 2", {"rules.yaml": base.store(A, ("b", "Rule b, new.", 2, "From b."))})
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assert_line(out, "MERGE", "rules.yaml")
        self.commit(self.kb, "update 2")
        before = self.read("rules.yaml")
        code, out = self.run_update()
        self.assertEqual(code, 0, out)
        self.assert_nothing_to_write(out)
        # Still said, so the rule gets to its home — as a file of the client's, not as work of the update.
        self.assertIn("`mine` is only here", self.assert_line(out, "LOCAL", "rules.yaml"))
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.read("rules.yaml"), before)

    def test_a_raised_counter_is_no_line_of_the_next_plan_and_the_record_follows_it(self):
        self.commit(self.kb, "counter", {"rules.yaml": base.store(("a", "Rule a.", 3, "From a. Again."), B)})
        self.commit(self.tpl, "release 2", {"rules.yaml": base.store(A, ("b", "Rule b, new.", 2, "From b."))})
        self.run_update("--apply")
        self.commit(self.kb, "update 2")
        text = self.read("rules.yaml")
        self.commit(self.kb, "counter again", {"rules.yaml": text.replace("counter: 3", "counter: 4")})
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assert_nothing_to_write(out)
        self.assert_no_line(out, "LOCAL", "rules.yaml")
        self.assertEqual(update.entry(json.loads(self.read(update.STATE_PATH))["files"]["rules.yaml"])[0],
                         update.fingerprint(self.kb / "rules.yaml"))

    def test_a_crlf_checkout_of_a_merged_store_is_no_merge(self):
        self.commit(self.kb, "own rule", {"rules.yaml": base.store(A, B, MINE)})
        self.commit(self.tpl, "release 2", {"rules.yaml": base.store(A, ("b", "Rule b, new.", 2, "From b."))})
        self.run_update("--apply")
        data = (self.kb / "rules.yaml").read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        (self.kb / "rules.yaml").write_bytes(data)
        self.commit(self.kb, "crlf")
        _, out = self.run_update()
        self.assert_nothing_to_write(out)

    def test_an_edited_foundation_rule_is_still_work_of_the_update(self):
        self.commit(self.kb, "edit", {"rules.yaml": base.store(("a", "Rule a, mine.", 1, "From a."), B, MINE)})
        _, out = self.run_update()
        self.assertIn("`a` was edited here", self.assert_line(out, "MERGE", "rules.yaml"))


if __name__ == "__main__":
    unittest.main()
