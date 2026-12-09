"""Tests for the restore point and `--rollback` of update.py (gap L18 of the update tests of 24.10.2026) — run with `tools/py -m unittest tools/template-update/test_rollback.py`.

Like test_update.py, every test builds a real template and a real knowledge base in a temporary directory; nothing is
mocked. A rollback is checked the way a person meets it: the files and the index as git sees them, and the next plan.
"""

import contextlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import update  # noqa: E402
from test_update import KB, TEMPLATE, git, lines_with, link_dir  # noqa: E402  (the names only — no test class comes along)


def tree(repo: Path) -> dict:
    """Every file git tracks or would track here, by content — the state a rollback must give back."""
    out = {}
    for rel in git(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard").split("\0"):
        if rel and (repo / rel).is_file():
            out[rel] = (repo / rel).read_bytes()
    return out


def plan_rows(out: str) -> list[str]:
    return sorted(ln.strip() for ln in out.splitlines()
                  if ln.startswith("  ") and ln.strip().split(" ")[0] in update.ACTIONS)


class RollbackTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        base = Path(self.tmp.name)
        self.tpl, self.kb = base / "template", base / "kb"
        self.make_repo(self.tpl, TEMPLATE)
        self.make_repo(self.kb, KB)

    def tearDown(self):
        self.tmp.cleanup()

    def make_repo(self, root, files):
        root.mkdir(parents=True)
        git(root, "init", "-q", "-b", "main")
        # Every git call — the test's and the update's — writes files the same way, as in a client's clone, whatever
        # the machine's global `core.autocrlf`: the rollback writes them as git checks them out there.
        git(root, "config", "core.autocrlf", "false")
        for rel, text in files.items():
            self.write(root, rel, text)
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "initial")

    def write(self, root, rel, text):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8") if isinstance(text, str) else text)

    def commit(self, root, message, files=None):
        for rel, text in (files or {}).items():
            self.write(root, rel, text)
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", message)

    def run_update(self, *args, source=True):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = update.main([*(["--source", str(self.tpl)] if source else []), "--target", str(self.kb), *args])
        return code, out.getvalue() + err.getvalue()

    def rollback(self, *args):
        return self.run_update("--rollback", *args, source=False)

    def points(self):
        path = update.restore_points_path(self.kb)
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []

    def status(self):
        return git(self.kb, "status", "--porcelain", "--untracked-files=all").strip()

    # -- the restore point ---------------------------------------------------------------

    def test_apply_keeps_a_restore_point_outside_the_tree(self):
        head = git(self.kb, "rev-parse", "HEAD").strip()
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        [point] = self.points()
        self.assertEqual(point["head"], head)
        self.assertIn("tools/lint/lint.py", point["written"])
        self.assertIn("skills/sa-setup/SKILL.md", point["written"])
        self.assertIn(update.STATE_PATH, point["written"])
        self.assertNotIn("restore-points", self.status(), "the restore point is never in the tree")
        self.assertIn("--rollback", out)

    def test_a_file_uncommitted_before_the_update_is_not_the_updates(self):
        self.write(self.kb, "context/projects/ERP/notes.md", "my work in progress\n")
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        [point] = self.points()
        self.assertIn("context/projects/ERP/notes.md", point["uncommitted_before"])
        self.assertNotIn("context/projects/ERP/notes.md", point["written"])

    # -- an update not committed ----------------------------------------------------------

    def test_rollback_of_an_uncommitted_update_gives_the_tree_back(self):
        before = tree(self.kb)
        self.run_update("--apply")
        code, out = self.rollback()
        self.assertEqual(code, 0, out)
        self.assertIn("RESTORE tools/lint/lint.py", out)
        self.assertIn("DROP    skills/sa-setup/SKILL.md", out)
        self.assertIn("Dry run", out)
        self.assertNotEqual(tree(self.kb), before, "the dry run writes nothing")
        code, out = self.rollback("--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual(tree(self.kb), before)
        self.assertEqual(self.status(), "")
        self.assertFalse((self.kb / "skills").exists(), "an emptied folder goes too")
        self.assertEqual(self.points(), [], "the restore point is used up")

    def test_the_plan_names_an_update_written_and_not_committed(self):
        self.run_update("--apply")
        code, out = self.run_update()
        self.assertEqual(code, 0, out)
        self.assertTrue(out.startswith("Previous update not finished:"), out)
        self.commit(self.kb, "update")
        code, out = self.run_update()
        self.assertNotIn("not finished", out)

    def test_an_update_stopped_half_way_is_named_and_rolled_back(self):
        before = tree(self.kb)
        update.mark_restore_point(self.kb, None, "c0ffee", None)  # the write began, the record was never written
        self.write(self.kb, "tools/lint/lint.py", "lint v2\n")
        self.write(self.kb, "skills/sa-setup/SKILL.md", "setup skill\n")
        code, out = self.run_update()
        self.assertTrue(out.startswith("Previous update not finished: it stopped"), out)
        code, out = self.rollback("--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("stopped before it finished", out)
        self.assertEqual(tree(self.kb), before)

    # -- an update committed --------------------------------------------------------------

    def test_rollback_of_a_committed_update_returns_files_and_the_plan(self):
        before = tree(self.kb)
        _, first = self.run_update()
        self.run_update("--apply")
        self.commit(self.kb, "chore(repo): update")
        code, out = self.rollback("--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("staged. Commit them as one commit", out)
        self.commit(self.kb, "chore(repo): rollback")
        self.assertEqual(tree(self.kb), before)
        _, again = self.run_update()
        self.assertEqual(plan_rows(again), plan_rows(first))

    def test_an_update_by_an_older_script_is_found_from_the_record_history(self):
        # An update written by a script that kept no restore point: the base is the commit before the one that
        # recorded the release.
        self.run_update("--apply")
        update.restore_points_path(self.kb).unlink()
        self.commit(self.kb, "chore(repo): update")
        before_update = git(self.kb, "rev-parse", "HEAD~1").strip()
        code, out = self.rollback()
        self.assertEqual(code, 0, out)
        self.assertIn(f"back to {before_update[:8]} (the commit before", out)
        self.rollback("--apply")
        self.commit(self.kb, "chore(repo): rollback")
        self.assertEqual(git(self.kb, "diff", "--name-only", before_update, "HEAD").strip(), "")

    def test_a_later_commit_by_the_update_script_belongs_to_the_update(self):
        # The second plan of the first update with migrations: the new script rewrites a file of the client and keeps
        # a restore point at the update's commit; the rollback goes back past both.
        self.run_update("--apply")
        update.restore_points_path(self.kb).unlink()
        self.commit(self.kb, "chore(repo): update")
        start = git(self.kb, "rev-parse", "HEAD~1").strip()
        state = update.load_state(self.kb)
        point = update.mark_restore_point(self.kb, state, state["commit"], None)
        self.write(self.kb, "context/projects/ERP/status.md", "my entity, new shape\n")
        update.close_restore_point(self.kb, point)
        self.commit(self.kb, "chore(repo): migrations")
        code, out = self.rollback("--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("RESTORE context/projects/ERP/status.md", out)
        self.assertNotIn("changed after the update too", out)
        self.commit(self.kb, "chore(repo): rollback")
        self.assertEqual(git(self.kb, "diff", "--name-only", start, "HEAD").strip(), "")

    def test_work_done_after_the_update_stays(self):
        self.run_update("--apply")
        self.commit(self.kb, "chore(repo): update")
        self.commit(self.kb, "docs(ERP): my work", {"context/projects/ERP/status.md": "my entity, later\n"})
        self.write(self.kb, "events/2026/11/x.jsonl", "{}\n")
        code, out = self.rollback("--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("LEAVE   context/projects/ERP/status.md", out)
        self.assertNotIn("events/", out)
        self.assertEqual((self.kb / "context/projects/ERP/status.md").read_text(encoding="utf-8"),
                         "my entity, later\n")
        self.assertTrue((self.kb / "events/2026/11/x.jsonl").is_file(), "history is never rolled back")
        self.assertEqual((self.kb / "tools/lint/lint.py").read_text(encoding="utf-8"), "lint v1\n")

    def test_a_tool_changed_after_the_update_is_named(self):
        self.run_update("--apply")
        self.commit(self.kb, "chore(repo): update")
        self.commit(self.kb, "fix(tools): by hand",
                    {"tools/lint/lint.py": "lint v2, fixed here\n", "context/projects/ERP/status.md": "later\n"})
        code, out = self.rollback()
        self.assertIn("RESTORE tools/lint/lint.py  — changed after the update too", out)

    def test_a_later_fix_of_a_tool_alone_is_named(self):
        # A commit that touches nothing but a file the update wrote is not the update's for that reason alone.
        self.run_update("--apply")
        self.commit(self.kb, "chore(repo): update")
        self.commit(self.kb, "fix(tools): by hand", {"tools/lint/lint.py": "lint v2, fixed here\n"})
        code, out = self.rollback()
        self.assertEqual(code, 0, out)
        self.assertIn("RESTORE tools/lint/lint.py  — changed after the update too", out)

    def test_a_change_not_committed_after_the_update_is_named(self):
        self.run_update("--apply")
        self.write(self.kb, "tools/lint/lint.py", "lint v2, fixed here\n")
        code, out = self.rollback()
        self.assertEqual(code, 0, out)
        self.assertIn("RESTORE tools/lint/lint.py  — changed after the update too", out)

    def test_a_tool_of_the_client_made_after_the_update_stays(self):
        # Only what the update wrote goes back: a file the client adds under tools/ later is theirs.
        self.run_update("--apply")
        self.commit(self.kb, "chore(repo): update")
        self.commit(self.kb, "feat(tools): my own tool", {"tools/custom/mine.py": "mine\n"})
        self.write(self.kb, "tools/custom/draft.py", "not committed yet\n")
        code, out = self.rollback("--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("LEAVE   tools/custom/mine.py", out)
        self.assertIn("LEAVE   tools/custom/draft.py", out)
        self.assertEqual((self.kb / "tools/custom/mine.py").read_text(encoding="utf-8"), "mine\n")
        self.assertTrue((self.kb / "tools/custom/draft.py").is_file())
        self.assertEqual((self.kb / "tools/lint/lint.py").read_text(encoding="utf-8"), "lint v1\n")

    def test_without_a_restore_point_the_record_says_what_is_the_updates(self):
        # An update by an older script: its files are the ones its record took in, not all of tools/.
        self.run_update("--apply")
        update.restore_points_path(self.kb).unlink()
        self.commit(self.kb, "chore(repo): update")
        self.commit(self.kb, "feat(tools): my own tool", {"tools/custom/mine.py": "mine\n"})  # in the same seconds
        self.commit(self.kb, "fix(tools): by hand", {"tools/lint/lint.py": "lint v2, fixed here\n"})
        code, out = self.rollback()
        self.assertEqual(code, 0, out)
        self.assertIn("LEAVE   tools/custom/mine.py", out)
        self.assertIn("RESTORE tools/lint/lint.py  — changed after the update too", out)
        self.assertIn("DROP    skills/sa-setup/SKILL.md", out)

    def test_an_uncommitted_update_by_an_older_script_takes_back_the_configuration_it_shipped(self):
        # The configuration a tool ships is added and never recorded; its file time ties it to the update's run. A file
        # of the client's from before the update, or from after it, is not the update's.
        self.older_script_takes_back_the_configuration(staged=False)

    def test_a_staged_update_by_an_older_script_takes_back_the_configuration_too(self):
        # A commit the hook refused leaves the update staged: the configuration it shipped is in no commit still.
        self.older_script_takes_back_the_configuration(staged=True)

    def older_script_takes_back_the_configuration(self, staged):
        self.write(self.kb, "tools/custom/early.py", "before the update\n")
        hour_ago = time.time() - 3600
        os.utime(self.kb / "tools/custom/early.py", (hour_ago, hour_ago))
        self.run_update("--apply")
        update.restore_points_path(self.kb).unlink()
        self.write(self.kb, "tools/custom/later.py", "after the update\n")
        later = time.time() + 600
        os.utime(self.kb / "tools/custom/later.py", (later, later))
        if staged:
            git(self.kb, "add", "-A")
        code, out = self.rollback("--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("DROP    tools/bridge/config.yaml", out)
        self.assertIn("DROP    tools/template-update/config.yaml", out)
        self.assertIn("LEAVE   tools/custom/early.py", out)
        self.assertIn("LEAVE   tools/custom/later.py", out)
        self.assertFalse((self.kb / "tools/bridge").exists())
        self.assertEqual((self.kb / "tools/lint/lint.py").read_text(encoding="utf-8"), "lint v1\n")

    # -- refusals ---------------------------------------------------------------------------

    def test_a_link_on_the_way_stops_the_rollback_before_it_writes(self):
        # The update added tools/bridge/; a link put there since would carry the removal outside the repository.
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        lint = (self.kb / "tools/lint/lint.py").read_bytes()
        outside = Path(self.tmp.name) / "outside"
        (self.kb / "tools/bridge").rename(outside)
        link_dir(outside, self.kb / "tools/bridge")
        before = {p.name: p.read_bytes() for p in outside.iterdir()}
        code, out = self.rollback("--apply")
        self.assertEqual(code, 2, out)
        self.assertIn("the rollback cannot write", out)
        self.assertIn("tools/bridge/", out)
        self.assertEqual({p.name: p.read_bytes() for p in outside.iterdir()}, before, "nothing outside was touched")
        self.assertEqual((self.kb / "tools/lint/lint.py").read_bytes(), lint, "nothing inside was written either")

    def test_nothing_to_roll_back_without_an_update(self):
        code, out = self.rollback()
        self.assertEqual(code, 2, out)
        self.assertIn("nothing to roll back", out)

    def test_the_installation_is_not_rolled_back(self):
        self.run_update("--apply")
        update.restore_points_path(self.kb).unlink()
        git(self.kb, "add", "-A")
        git(self.kb, "commit", "-q", "--amend", "-m", "installation")  # the record goes back to the root commit
        code, out = self.rollback()
        self.assertEqual(code, 2, out)
        self.assertIn("installation", out)

    def test_rollback_takes_no_source_or_only(self):
        self.run_update("--apply")
        code, out = self.run_update("--rollback")  # with --source
        self.assertEqual(code, 2, out)
        self.assertIn("--rollback takes none of", out)

    def test_another_update_station_does_not_roll_back(self):
        self.commit(self.kb, "station", {update.DEPLOYMENT_FILE: "update_station: elsewhere\n"})
        self.write(self.kb, "CLAUDE.local.md", "person: me\nstation: here\n")
        self.write(self.kb, update.STATE_PATH, json.dumps({"commit": "c0ffee", "files": {}}))
        code, out = self.rollback("--apply")
        self.assertEqual(code, 2, out)
        self.assertIn("names elsewhere as the station", out)

    # -- steps the station owes ----------------------------------------------------------

    def test_changed_skills_ask_for_the_station_links(self):
        self.commit(self.tpl, "links", {"tools/sync-skills.sh": "#!/bin/sh\n"})
        self.commit(self.kb, "links", {"tools/sync-skills.sh": "#!/bin/sh\n"})
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("run `bash tools/sync-skills.sh`", out)
        self.commit(self.kb, "update")
        code, out = self.rollback("--apply")
        self.assertIn("run `bash tools/sync-skills.sh`", out)

    def test_no_link_step_when_no_skill_or_role_changed(self):
        self.commit(self.tpl, "links", {"tools/sync-skills.sh": "#!/bin/sh\n", "skills/sa-setup/SKILL.md": "x\n"})
        self.commit(self.kb, "links", {"tools/sync-skills.sh": "#!/bin/sh\n", "skills/sa-setup/SKILL.md": "x\n"})
        code, out = self.run_update("--apply", "--only", "tools/lint")
        self.assertEqual(code, 0, out)
        self.assertNotIn("sync-skills", out)


if __name__ == "__main__":
    unittest.main()
