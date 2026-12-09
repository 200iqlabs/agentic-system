"""Tests for close.py — run with `tools/py -m unittest tools/tasks/test_close.py`.

Each test builds a throwaway git repository: the neutral task contract pointed at a flat
scope root (and, where the case needs it, a department), an entity with a board and a
tasks/ directory, and a first commit. The pass is called in-process through main(), and
once through a real post-commit hook, so the environment git hands a hook — the temporary
index of a commit that names its paths included — is part of what is checked.
"""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
# The neutral task contract and close settings the tests were written for: the neutral copy in tools/_neutral/
# keeps them, and the files beside this one are this repository's own, which the tools read by default.
NEUTRAL_SCHEMA = HERE.parents[1] / "tools" / "_neutral" / "tools" / "tasks" / "schema.yaml"
NEUTRAL_CLOSE = HERE.parents[1] / "tools" / "_neutral" / "tools" / "tasks" / "close.yaml"
sys.path.insert(0, str(HERE))
import close  # noqa: E402

import yaml  # noqa: E402

TODAY = "2026-10-01"
ENTITY = "context/projects/ALPHA"

BOARD = """# ALPHA — Status

> **Last updated:** 2026-09-20

| State | Item | Waiting on | Note |
|:---:|---|---|---|
{rows}

## Tasks

<!-- AUTO:START -->
| ID | State | Task | Owner | Start | Due |
|---|:---:|---|---|---|---|
<!-- AUTO:END -->
"""


def run(cmd, cwd, env=None, check=True):
    done = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", env=env)
    if check and done.returncode != 0:
        raise AssertionError(f"{cmd}: {done.stdout}{done.stderr}")
    return done


class Repo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.env_backup = {k: os.environ.get(k) for k in
                           ("CLOSE_PASS_ACTIVE", "CLOSE_PASS_OFF", "GIT_INDEX_FILE")}
        for k in self.env_backup:
            os.environ.pop(k, None)
        default_config = close.DEFAULT_CONFIG
        close.DEFAULT_CONFIG = NEUTRAL_CLOSE
        self.addCleanup(setattr, close, "DEFAULT_CONFIG", default_config)
        schema = yaml.safe_load(NEUTRAL_SCHEMA.read_text(encoding="utf-8"))
        schema["entity_roots"] = ["context/projects"]
        schema["departments"] = {"roots": ["departments"], "marker": "box.yaml",
                                 "projects_dir": "projects"}
        schema.pop("template_example_entity", None)
        schema["id_prefix"] = "TST"
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(schema, allow_unicode=True))
        self.write("tools/context-lint/config.yaml",
                   "thresholds:\n  status_closed_rows_kept: 3\n")
        self.write("context/tasks/README.md", "# Registry\n")
        run(["git", "init", "-q", "-b", "main"], self.root)
        run(["git", "config", "user.email", "t@example.com"], self.root)
        run(["git", "config", "user.name", "Test"], self.root)
        run(["git", "config", "commit.gpgsign", "false"], self.root)

    def tearDown(self):
        for k, v in self.env_backup.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.tmp.cleanup()

    # --- building blocks -------------------------------------------------------------

    def write(self, rel, text) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def read(self, rel) -> str:
        return (self.root / rel).read_text(encoding="utf-8")

    def task(self, slug, tid, status="open", closed="", entity=ENTITY, extra="", body="\nBody.\n"):
        header = (f"id: {tid}\ntitle: \"Task {tid}\"\nowner: alice\nstatus: {status}\n"
                  f"priority: normal\ncreated: 2026-09-01\n")
        if closed:
            header += f"closed: {closed}\n"
        header += extra
        tasks_dir = "context/tasks" if entity == "context/tasks" else f"{entity}/tasks"
        return self.write(f"{tasks_dir}/{slug}.md", f"---\n{header}---\n{body}")

    def board(self, rows=(), entity=ENTITY):
        return self.write(f"{entity}/status.md", BOARD.format(rows="\n".join(rows)))

    def commit_all(self, message="init"):
        run(["git", "add", "-A"], self.root)
        run(["git", "commit", "-q", "-m", message], self.root)

    def close(self, *args, expect=0) -> str:
        err, out = io.StringIO(), io.StringIO()
        with redirect_stderr(err), redirect_stdout(out):
            code = close.main(["--root", str(self.root), "--schema", "tools/tasks/schema.yaml",
                               "--today", TODAY, *args])
        self.assertEqual(code, expect, err.getvalue() + out.getvalue())
        return err.getvalue() + out.getvalue()

    def log(self) -> list[str]:
        return run(["git", "log", "--format=%s"], self.root).stdout.splitlines()

    def message(self) -> str:
        """The whole message of the last commit: a title the pass had to cut (D762) keeps its
        full text in the body."""
        return run(["git", "log", "-1", "--format=%B"], self.root).stdout

    def status(self) -> str:
        return run(["git", "status", "--porcelain"], self.root).stdout

    def head_files(self) -> set[str]:
        return set(run(["git", "ls-tree", "-r", "--name-only", "HEAD"], self.root).stdout.split())

    def close_task_and_commit(self, slug, tid, closed="2026-09-30", extra=""):
        self.task(slug, tid, status="done", closed=closed, extra=extra)
        run(["git", "add", "-A"], self.root)
        run(["git", "commit", "-q", "-m", f"close {tid}"], self.root)


class Archive(Repo):
    def test_closing_commit_is_followed_by_a_commit_of_the_pass(self):
        self.board(["| 🟢 | **Old thing** | — | — |"])
        self.task("first", "TST-1")
        self.write(f"{ENTITY}/data/notes.md", "See [the task](../tasks/first.md).\n")
        self.commit_all()
        self.close_task_and_commit("first", "TST-1")
        report = self.close("commit")
        files = self.head_files()
        self.assertIn(f"{ENTITY}/tasks/_archive/first.md", files)
        self.assertNotIn(f"{ENTITY}/tasks/first.md", files)
        self.assertIn("../tasks/_archive/first.md", self.read(f"{ENTITY}/data/notes.md"))
        board = self.read(f"{ENTITY}/status.md")
        self.assertIn("**Task TST-1** — closed 2026-09-30 (`TST-1`) | — | [task](tasks/_archive/first.md) |", board)
        self.assertLess(board.index("TST-1"), board.index("Old thing"), "new row goes on top")
        self.assertIn("Last updated:** 2026-10-01", board)
        subject = self.log()[0]
        self.assertTrue(subject.startswith("docs(ALPHA): 1 closed task(s) moved to the archive"), subject)
        self.assertIn("links repointed in 1 file(s)", self.message())
        self.assertLessEqual(len(subject), 100, "the title fits the length standard")
        self.assertEqual(self.status(), "", "the pass leaves nothing uncommitted")
        self.assertIn("Knowledge check", report)
        self.assertIn("--source TST-1", report)

    def test_links_outside_the_entity_go_in_commits_of_their_own(self):
        self.board()
        self.task("first", "TST-1")
        self.write("context/projects/BETA/status.md", "# BETA\n")
        self.write("context/projects/BETA/data/x.md", "See [it](../../ALPHA/tasks/first.md).\n")
        self.write("tools/README.md", "See [it](../context/projects/ALPHA/tasks/first.md).\n")
        self.write("misc/notes.md", "See [it](../context/projects/ALPHA/tasks/first.md).\n")
        self.commit_all()
        self.close_task_and_commit("first", "TST-1")
        self.close("commit")
        subjects = self.log()[:4]
        self.assertTrue(subjects[3].startswith("docs(ALPHA):"), subjects)
        self.assertNotIn("links repointed", subjects[3], "nothing inside ALPHA linked to the task")
        outside = sorted(subjects[:3])
        self.assertTrue(outside[0].startswith("docs(BETA): links to the tasks of ALPHA"), outside)
        self.assertTrue(outside[1].startswith("docs(repo):"), outside)
        self.assertTrue(outside[2].startswith("docs(tools):"), outside)
        changed = run(["git", "show", "--name-only", "--format=", "HEAD~3"], self.root).stdout.split()
        self.assertNotIn("tools/README.md", changed, "the archive commit carries only its entity")
        self.assertIn("ALPHA/tasks/_archive/first.md", self.read("context/projects/BETA/data/x.md"))
        self.assertEqual(self.status(), "")

    def test_link_in_a_yaml_file_is_repointed_too(self):
        self.board()
        self.task("first", "TST-1")
        self.write(f"{ENTITY}/data/register.yaml",
                   "rows:\n  - id: sync\n    repair: \"see [the task](../tasks/first.md)\"\n")
        self.commit_all()
        self.close_task_and_commit("first", "TST-1")
        self.close("commit")
        self.assertIn("[the task](../tasks/_archive/first.md)",
                      self.read(f"{ENTITY}/data/register.yaml"))
        self.assertIn("links repointed in 1 file(s)", self.message())
        self.assertEqual(self.status(), "")

    def test_outside_file_the_archive_commit_already_brought_up_to_date(self):
        """The registry's index is regenerated inside the archive commit by the pre-commit
        hook; the per-scope commit then has nothing to carry and must not report a failure."""
        self.board()
        self.task("first", "TST-1")
        self.write("tools/README.md", "See [it](../context/projects/ALPHA/tasks/first.md).\n")
        self.commit_all()
        hook = self.write(".git/hooks/pre-commit",
                          "#!/bin/sh\nif [ -n \"$CLOSE_PASS_ACTIVE\" ]; then\n"
                          "  printf 'See [it](../context/projects/ALPHA/tasks/_archive/first.md).\\n' > tools/README.md\n"
                          "  git add tools/README.md\nfi\n")
        hook.chmod(0o755)
        self.close_task_and_commit("first", "TST-1")
        report = self.close("commit")
        self.assertNotIn("not repointed", report)
        self.assertTrue(self.log()[0].startswith("docs(ALPHA):"), self.log()[:2])
        self.assertIn("_archive/first.md", self.read("tools/README.md"))
        self.assertEqual(self.status(), "")

    def test_link_in_a_file_with_somebody_elses_changes_is_named(self):
        self.board()
        self.task("first", "TST-1")
        self.write("tools/README.md", "See [it](../context/projects/ALPHA/tasks/first.md).\n")
        self.commit_all()
        self.close_task_and_commit("first", "TST-1")
        with open(self.root / "tools/README.md", "a", encoding="utf-8") as fh:
            fh.write("Work in progress.\n")
        report = self.close("commit")
        self.assertIn("not repointed and stay dead", report)
        self.assertIn("tools/README.md", report)
        self.assertIn("tasks/first.md", self.read("tools/README.md"))
        self.assertEqual(self.status().strip(), "M tools/README.md")

    def test_a_file_somebody_edits_during_the_archive_commit_is_left_to_them(self):
        """09.10: the archive commit's pre-commit hook ran for a minute and a half, another
        session wrote a section into a file outside the entity meanwhile, and the commit of
        that file's repointed link took the section along. The hook plays that session."""
        self.board()
        self.task("first", "TST-1")
        self.write("outputs/stance.md", "# Stance\n\nSee [it](../context/projects/ALPHA/tasks/first.md).\n")
        self.commit_all()
        hook = self.write(".git/hooks/pre-commit",
                          "#!/bin/sh\nif [ -n \"$CLOSE_PASS_ACTIVE\" ] && ! grep -q Decisions outputs/stance.md; then\n"
                          "  printf '\\n## Decisions of 09.10\\n' >> outputs/stance.md\nfi\n")
        hook.chmod(0o755)
        self.close_task_and_commit("first", "TST-1")
        report = self.close("commit")
        committed = run(["git", "show", "HEAD:outputs/stance.md"], self.root).stdout
        self.assertNotIn("Decisions of 09.10", committed, "the other session's section is not the pass's to commit")
        self.assertIn("tasks/first.md", committed, "its link stays dead, like in any file with somebody's changes")
        self.assertIn("## Decisions of 09.10", self.read("outputs/stance.md"))
        self.assertIn("tasks/first.md", self.read("outputs/stance.md"), "the pass does not write into the file")
        self.assertIn("not repointed and stay dead", report)
        self.assertIn("outputs/stance.md", report)
        self.assertEqual(self.status().strip(), "M outputs/stance.md")

    def test_a_file_changed_between_its_repair_and_its_commit_is_not_committed(self):
        """The narrower window: somebody writes the file after the pass repointed its link
        and before the commit takes it."""
        self.board()
        self.task("first", "TST-1")
        self.write("outputs/stance.md", "See [it](../context/projects/ALPHA/tasks/first.md).\n")
        self.write("tools/README.md", "See [it](../context/projects/ALPHA/tasks/first.md).\n")
        self.commit_all()
        self.close_task_and_commit("first", "TST-1")
        real = close.relink.apply

        def and_somebody_writes(root, links, own, *args, **kwargs):
            written = real(root, links, own, *args, **kwargs)
            if "outputs/stance.md" in written:
                with open(self.root / "outputs/stance.md", "a", encoding="utf-8") as fh:
                    fh.write("Work in progress.\n")
            return written

        with mock.patch.object(close.relink, "apply", and_somebody_writes):
            report = self.close("commit")
        committed = run(["git", "show", "HEAD:outputs/stance.md"], self.root).stdout
        self.assertNotIn("Work in progress", committed)
        self.assertIn("Work in progress", self.read("outputs/stance.md"))
        self.assertIn("changed by somebody else", report)
        self.assertIn("outputs/stance.md", report)
        self.assertIn("_archive/first.md", run(["git", "show", "HEAD:tools/README.md"], self.root).stdout,
                      "the other scope's file is committed as before")
        self.assertEqual(self.status().strip(), "M outputs/stance.md")

    def test_a_refused_outside_commit_keeps_what_somebody_wrote_meanwhile(self):
        self.board()
        self.task("first", "TST-1")
        self.write("outputs/stance.md", "See [it](../context/projects/ALPHA/tasks/first.md).\n")
        self.commit_all()
        hook = self.write(".git/hooks/pre-commit",
                          "#!/bin/sh\nif git diff --cached --name-only | grep -q outputs/stance.md; then\n"
                          "  printf 'Work in progress.\\n' >> outputs/stance.md\n  exit 1\nfi\n")
        hook.chmod(0o755)
        self.close_task_and_commit("first", "TST-1")
        report = self.close("commit")
        self.assertIn("Work in progress", self.read("outputs/stance.md"), "a refused commit wipes nobody's text")
        self.assertIn("changed by somebody else", report)
        self.assertIn("tasks/first.md", run(["git", "show", "HEAD:outputs/stance.md"], self.root).stdout)

    def hook_that_writes_and_refuses(self, rel):
        """A pre-commit hook playing another session: during the pass's own commit it writes
        into `rel`, as a session does in the minute the real hook runs, and refuses the commit."""
        hook = self.write(".git/hooks/pre-commit",
                          "#!/bin/sh\nif [ -n \"$CLOSE_PASS_ACTIVE\" ]; then\n"
                          f"  printf 'Work in progress.\\n' >> {rel}\n  exit 1\nfi\n")
        hook.chmod(0o755)

    def test_a_refused_archive_commit_keeps_what_somebody_wrote_in_the_board(self):
        """The archive commit of the entity itself runs the pre-commit hook for a minute and
        more. Putting back what the pass wrote must not put back somebody's text with it."""
        self.board(["| 🟢 | **Old thing** | — | — |"])
        self.task("first", "TST-1")
        self.write(f"{ENTITY}/data/notes.md", "See [the task](../tasks/first.md).\n")
        self.commit_all()
        self.hook_that_writes_and_refuses(f"{ENTITY}/status.md")
        self.close_task_and_commit("first", "TST-1")
        report = self.close("commit", expect=1)
        self.assertIn("Work in progress", self.read(f"{ENTITY}/status.md"),
                      "a refused commit wipes nobody's text")
        self.assertIn(f"{ENTITY}/status.md", report)
        self.assertIn("somebody else", report)
        self.assertNotIn("everything put back", report, "the report does not claim what is not true")
        self.assertTrue((self.root / ENTITY / "tasks/first.md").exists(), "the task is back")
        self.assertFalse((self.root / ENTITY / "tasks/_archive/first.md").exists())
        self.assertIn("../tasks/first.md", self.read(f"{ENTITY}/data/notes.md"),
                      "a file that holds only the pass's text is back as HEAD has it")
        self.assertEqual(self.status().strip(), f"M {ENTITY}/status.md")

    def test_a_refused_archive_commit_keeps_what_somebody_wrote_in_a_repointed_file(self):
        self.board()
        self.task("first", "TST-1")
        self.write(f"{ENTITY}/data/notes.md", "See [the task](../tasks/first.md).\n")
        self.write(f"{ENTITY}/data/other.md", "Also [the task](../tasks/first.md).\n")
        self.commit_all()
        self.hook_that_writes_and_refuses(f"{ENTITY}/data/notes.md")
        self.close_task_and_commit("first", "TST-1")
        report = self.close("commit", expect=1)
        self.assertIn("Work in progress", self.read(f"{ENTITY}/data/notes.md"))
        self.assertIn(f"{ENTITY}/data/notes.md", report)
        self.assertNotIn(f"{ENTITY}/data/other.md", report, "only the changed file is named")
        self.assertIn("../tasks/first.md", self.read(f"{ENTITY}/data/other.md"))
        self.assertNotIn("_archive", self.read(f"{ENTITY}/data/other.md"))
        self.assertTrue((self.root / ENTITY / "tasks/first.md").exists())
        self.assertEqual(self.status().strip(), f"M {ENTITY}/data/notes.md")

    def test_a_board_left_for_somebodys_text_keeps_its_archive_with_it(self):
        """The rows the pass aged out of the board are in the archive the pass wrote; putting
        that back while the board stays leaves the rows in neither."""
        self.board([f"| 🟢 | **Thing of {d}.09** | — | — |" for d in (28, 27, 29, 26)])
        self.task("first", "TST-1")
        self.commit_all()
        self.hook_that_writes_and_refuses(f"{ENTITY}/status.md")
        self.close_task_and_commit("first", "TST-1")
        self.close("commit", expect=1)
        board = self.read(f"{ENTITY}/status.md")
        self.assertIn("Work in progress", board)
        self.assertNotIn("Thing of 26.09", board, "the pass's change is still in the board")
        self.assertIn("Thing of 26.09", self.read(f"{ENTITY}/status_archive.md"),
                      "so the row it moved is still in the archive")

    def test_an_archived_task_somebody_wrote_in_is_not_restored_beside_it(self):
        """Restoring the task to its place while the archived copy stays would leave two files
        of one id."""
        self.board()
        self.task("first", "TST-1")
        self.commit_all()
        self.hook_that_writes_and_refuses(f"{ENTITY}/tasks/_archive/first.md")
        self.close_task_and_commit("first", "TST-1")
        report = self.close("commit", expect=1)
        self.assertIn("Work in progress", self.read(f"{ENTITY}/tasks/_archive/first.md"))
        self.assertFalse((self.root / ENTITY / "tasks/first.md").exists())
        self.assertIn(f"{ENTITY}/tasks/_archive/first.md", report)

    def test_a_refused_archive_commit_nobody_wrote_during_puts_everything_back(self):
        self.board()
        self.task("review", "TST-1")
        self.write(f"{ENTITY}/data/notes.md", "See [the task](../tasks/review.md).\n")
        self.commit_all()
        hook = self.write(".git/hooks/pre-commit",
                          "#!/bin/sh\n[ -n \"$CLOSE_PASS_ACTIVE\" ] && exit 1\nexit 0\n")
        hook.chmod(0o755)
        self.close_task_and_commit("review", "TST-1", extra="repeat: monthly\ndue: 2026-09-30\n")
        report = self.close("commit", expect=1)
        self.assertIn("everything put back", report)
        self.assertEqual(self.status(), "", "the pass leaves nothing behind")
        live = [p.name for p in (self.root / ENTITY / "tasks").iterdir()]
        self.assertEqual(live, ["review.md"], "neither the successor nor the archive copy remains")

    def test_a_region_the_hook_regenerated_before_refusing_is_not_somebodys_text(self):
        """The real pre-commit hook recomputes the AUTO region of a board in the working tree.
        That text is generated, so a refusal after it still puts the board back."""
        self.board()
        self.task("first", "TST-1")
        self.commit_all()
        hook = self.write(".git/hooks/pre-commit",
                          "#!/bin/sh\nif [ -n \"$CLOSE_PASS_ACTIVE\" ]; then\n"
                          f"  sed -i 's/^|---|:---:|---|---|---|---|$/&\\n| TST-9 | open | Regenerated | alice | | |/' {ENTITY}/status.md\n"
                          "  exit 1\nfi\n")
        hook.chmod(0o755)
        self.close_task_and_commit("first", "TST-1")
        report = self.close("commit", expect=1)
        self.assertIn("everything put back", report)
        self.assertEqual(self.status(), "")
        self.assertNotIn("Regenerated", self.read(f"{ENTITY}/status.md"))

    def test_a_second_run_changes_nothing(self):
        self.board()
        self.close_task_and_commit("first", "TST-1")
        self.close("commit")
        before = self.log()
        self.close("commit")
        self.close("entity", ENTITY)
        self.assertEqual(self.log(), before)

    def test_dirty_board_leaves_the_entity_alone(self):
        self.board()
        self.close_task_and_commit("first", "TST-1")
        (self.root / ENTITY / "status.md").write_text("changed by another session\n", encoding="utf-8")
        before = self.log()
        report = self.close("commit")
        self.assertEqual(self.log(), before)
        self.assertIn("uncommitted changes", report)
        self.assertTrue((self.root / ENTITY / "tasks/first.md").exists())

    def regenerate_elsewhere(self, rel=f"{ENTITY}/status.md", staged=False):
        """What another session's registry run leaves on disk: a row in the AUTO region of the
        board that HEAD does not have (staged when the case needs it)."""
        path = self.root / rel
        path.write_text(path.read_text(encoding="utf-8").replace(
            "<!-- AUTO:END -->", "| TST-9 | open | Another session's task | alice | | |\n<!-- AUTO:END -->"),
            encoding="utf-8")
        if staged:
            run(["git", "add", rel], self.root)

    def test_board_differing_only_in_its_generated_region_is_closed_from_head(self):
        """Every session that regenerates the registry rewrites the AUTO region on disk, so the
        board is nearly always modified: that alone is nobody's work in progress."""
        self.board(["| 🟢 | **Old thing** | — | — |"])
        self.task("first", "TST-1")
        self.commit_all()
        self.close_task_and_commit("first", "TST-1")
        before = run(["git", "show", f"HEAD:{ENTITY}/status.md"], self.root).stdout
        self.regenerate_elsewhere()
        report = self.close("commit")
        self.assertNotIn("uncommitted changes", report)
        files = self.head_files()
        self.assertIn(f"{ENTITY}/tasks/_archive/first.md", files)
        self.assertNotIn(f"{ENTITY}/tasks/first.md", files)
        committed = run(["git", "show", f"HEAD:{ENTITY}/status.md"], self.root).stdout
        row = [l for l in committed.splitlines() if l.startswith("| 🟢") and "TST-1" in l]
        self.assertEqual(len(row), 1, committed)
        self.assertNotIn("TST-9", committed, "the other session's generated state stays out of the commit")
        self.assertEqual(committed.replace(row[0] + "\n", "").replace(
            "Last updated:** 2026-10-01", "Last updated:** 2026-09-20"), before,
            "outside the new row and the date the committed board is HEAD's, AUTO region included")
        self.assertTrue(self.log()[0].startswith("docs(ALPHA): 1 closed task(s) moved to the archive"))

    def test_board_changed_in_its_hand_written_part_is_still_left_alone(self):
        self.board()
        self.close_task_and_commit("first", "TST-1")
        self.regenerate_elsewhere()
        path = self.root / ENTITY / "status.md"
        path.write_text(path.read_text(encoding="utf-8").replace(
            "## Tasks", "A line another session is writing.\n\n## Tasks"), encoding="utf-8")
        before = self.log()
        report = self.close("commit")
        self.assertEqual(self.log(), before)
        self.assertIn("uncommitted changes", report)
        self.assertTrue((self.root / ENTITY / "tasks/first.md").exists())
        self.assertIn("A line another session is writing.", self.read(f"{ENTITY}/status.md"))

    def test_board_with_a_staged_generated_change_is_still_left_alone(self):
        self.board()
        self.close_task_and_commit("first", "TST-1")
        self.regenerate_elsewhere(staged=True)
        before = self.log()
        report = self.close("commit")
        self.assertEqual(self.log(), before)
        self.assertIn("uncommitted changes", report)
        self.assertTrue((self.root / ENTITY / "tasks/first.md").exists())
        self.assertIn("TST-9", run(["git", "diff", "--cached"], self.root).stdout, "still staged")

    def test_a_dirty_status_archive_leaves_the_entity_alone_even_beside_a_generated_board(self):
        self.board()
        self.write(f"{ENTITY}/status_archive.md", "# ALPHA — archive\n")
        self.close_task_and_commit("first", "TST-1")
        self.regenerate_elsewhere()
        with open(self.root / ENTITY / "status_archive.md", "a", encoding="utf-8") as fh:
            fh.write("\nA row another session is writing.\n")
        before = self.log()
        report = self.close("commit")
        self.assertEqual(self.log(), before)
        self.assertIn("uncommitted changes", report)
        self.assertTrue((self.root / ENTITY / "tasks/first.md").exists())

    def test_dirty_task_is_skipped_and_the_others_archived(self):
        self.board()
        self.task("second", "TST-2", status="done", closed="2026-09-29")
        self.commit_all()
        self.close_task_and_commit("first", "TST-1")
        with open(self.root / ENTITY / "tasks/second.md", "a", encoding="utf-8") as fh:
            fh.write("\nA report another session is still writing.\n")
        self.close("commit")
        files = self.head_files()
        self.assertIn(f"{ENTITY}/tasks/_archive/first.md", files)
        self.assertIn(f"{ENTITY}/tasks/second.md", files)
        self.assertEqual(self.status().strip(), f"M {ENTITY}/tasks/second.md")

    def test_recurring_task_gets_its_successor_in_the_same_commit(self):
        self.board()
        self.task("review", "TST-1", extra="repeat: monthly\ndue: 2026-09-30\n")
        self.commit_all()
        self.close_task_and_commit("review", "TST-1", extra="repeat: monthly\ndue: 2026-09-30\n")
        self.close("commit")
        files = self.head_files()
        live = [f for f in files if f.startswith(f"{ENTITY}/tasks/") and "/_archive/" not in f]
        self.assertEqual(len(live), 1, files)
        text = self.read(live[0])
        self.assertIn("id: TST-2", text)
        self.assertIn("status: todo", text)
        self.assertIn("next occurrence opened (TST-2)", self.message())

    def test_row_the_agent_wrote_wins(self):
        self.board(["| 🟢 | **Shipped the thing (`TST-1`)** | — | [task](tasks/first.md) |"])
        self.close_task_and_commit("first", "TST-1")
        self.close("commit")
        board = self.read(f"{ENTITY}/status.md")
        self.assertEqual(board.count("TST-1"), 1)
        self.assertIn("[task](tasks/_archive/first.md)", board)

    def test_old_leftover_is_archived_without_a_row(self):
        self.board()
        self.close_task_and_commit("first", "TST-1", closed="2026-08-01")
        self.close("commit")
        self.assertIn(f"{ENTITY}/tasks/_archive/first.md", self.head_files())
        self.assertNotIn("TST-1", self.read(f"{ENTITY}/status.md"))

    def test_registry_task_is_archived_without_a_board(self):
        self.task("org-wide", "TST-1", entity="context/tasks")
        self.commit_all()
        self.task("org-wide", "TST-1", status="done", closed="2026-09-30", entity="context/tasks")
        self.commit_all("close")
        self.close("commit")
        self.assertIn("context/tasks/_archive/org-wide.md", self.head_files())
        self.assertTrue(self.log()[0].startswith("docs(tasks):"))

    def test_generated_registry_index_does_not_touch_the_registry(self):
        self.board()
        self.task("org-wide", "TST-1", status="done", closed="2026-09-30", entity="context/tasks")
        self.commit_all()
        self.write("context/tasks/_index.md", "generated\n")
        self.task("first", "TST-2")
        self.commit_all("index and an entity task")
        before = self.log()
        self.close("commit")
        self.assertEqual(self.log(), before)
        self.assertTrue((self.root / "context/tasks/org-wide.md").exists())

    def test_project_of_a_department(self):
        self.write("departments/SALES/box.yaml", "collections: {}\n")
        proj = "departments/SALES/projects/EXPORT"
        self.board(entity=proj)
        self.task("one", "TST-1", entity=proj)
        self.commit_all()
        self.task("one", "TST-1", status="done", closed="2026-09-30", entity=proj)
        self.commit_all("close")
        self.close("commit")
        self.assertIn(f"{proj}/tasks/_archive/one.md", self.head_files())
        self.assertTrue(self.log()[0].startswith("docs(EXPORT):"), self.log()[0])

    def test_project_of_the_company(self):
        schema = yaml.safe_load(self.read("tools/tasks/schema.yaml"))
        schema["company"] = "company"
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(schema, allow_unicode=True))
        proj = "company/projects/GRANT"
        self.board(entity=proj)
        self.task("one", "TST-1", entity=proj)
        self.commit_all()
        self.task("one", "TST-1", status="done", closed="2026-09-30", entity=proj)
        self.commit_all("close")
        self.close("commit")
        self.assertIn(f"{proj}/tasks/_archive/one.md", self.head_files())
        self.assertTrue(self.log()[0].startswith("docs(GRANT):"), self.log()[0])


class GeneratedOnly(Repo):
    """`generated_only`: a path differing from HEAD only between its AUTO markers — and in
    every other case False, because a doubt is somebody's work in progress."""

    BOARD_PATH = f"{ENTITY}/status.md"

    def setUp(self):
        super().setUp()
        self.board(["| 🟢 | **Old thing** | — | — |"])
        self.commit_all()

    def edit(self, old, new, rel=BOARD_PATH):
        path = self.root / rel
        path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")

    def test_unchanged_file(self):
        self.assertTrue(close.generated_only(self.root, self.BOARD_PATH))

    def test_a_change_between_the_markers_only(self):
        self.edit("<!-- AUTO:END -->", "| TST-9 | open | Generated | alice | | |\n<!-- AUTO:END -->")
        self.assertTrue(close.generated_only(self.root, self.BOARD_PATH))
        self.assertEqual(close.generated_base(self.root, self.BOARD_PATH),
                         run(["git", "show", f"HEAD:{self.BOARD_PATH}"], self.root).stdout)

    def test_a_change_outside_the_markers(self):
        self.edit("| 🟢 | **Old thing** | — | — |", "| 🟢 | **Old thing, edited** | — | — |")
        self.assertFalse(close.generated_only(self.root, self.BOARD_PATH))

    def test_a_change_both_inside_and_outside_the_markers(self):
        self.edit("<!-- AUTO:END -->", "| TST-9 | open | Generated | alice | | |\n<!-- AUTO:END -->")
        self.edit("# ALPHA — Status", "# ALPHA — Status, edited")
        self.assertFalse(close.generated_only(self.root, self.BOARD_PATH))

    def test_a_generated_change_that_is_staged(self):
        self.edit("<!-- AUTO:END -->", "| TST-9 | open | Generated | alice | | |\n<!-- AUTO:END -->")
        run(["git", "add", self.BOARD_PATH], self.root)
        self.assertFalse(close.generated_only(self.root, self.BOARD_PATH))

    def test_a_staged_change_with_the_disk_back_at_head(self):
        self.edit("# ALPHA — Status", "# ALPHA — Status, edited")
        run(["git", "add", self.BOARD_PATH], self.root)
        self.edit("# ALPHA — Status, edited", "# ALPHA — Status")
        self.assertFalse(close.generated_only(self.root, self.BOARD_PATH),
                         "the index differs from HEAD although the disk does not")

    def test_no_markers(self):
        self.write(self.BOARD_PATH, "# ALPHA — Status\n\nNo generated region here.\n")
        self.commit_all("no markers")
        self.assertFalse(close.generated_only(self.root, self.BOARD_PATH))

    def test_markers_lost_on_disk(self):
        self.edit("<!-- AUTO:START -->\n", "")
        self.assertFalse(close.generated_only(self.root, self.BOARD_PATH))

    def test_two_marker_pairs(self):
        text = self.read(self.BOARD_PATH)
        self.write(self.BOARD_PATH, text + "\n" + text[text.index("<!-- AUTO:START -->"):])
        self.commit_all("two pairs")
        self.edit("<!-- AUTO:END -->", "| TST-9 | open | Generated | alice | | |\n<!-- AUTO:END -->")
        self.assertFalse(close.generated_only(self.root, self.BOARD_PATH))

    def test_markers_in_the_wrong_order(self):
        self.write(self.BOARD_PATH, "# ALPHA\n\n<!-- AUTO:END -->\nrows\n<!-- AUTO:START -->\n")
        self.commit_all("reversed")
        self.edit("rows", "other rows")
        self.assertFalse(close.generated_only(self.root, self.BOARD_PATH))

    def test_path_missing_in_head(self):
        self.write(f"{ENTITY}/new.md", "<!-- AUTO:START -->\n<!-- AUTO:END -->\n")
        self.assertFalse(close.generated_only(self.root, f"{ENTITY}/new.md"))

    def test_path_missing_on_disk(self):
        (self.root / self.BOARD_PATH).unlink()
        self.assertFalse(close.generated_only(self.root, self.BOARD_PATH))

    def test_path_not_utf8_on_disk(self):
        (self.root / self.BOARD_PATH).write_bytes(b"\xff\xfe not text")
        self.assertFalse(close.generated_only(self.root, self.BOARD_PATH))


class Aging(Repo):
    def rows(self, days):
        return [f"| 🟢 | **Thing of {d}.09** | — | — |" for d in days]

    def test_oldest_dated_rows_go_to_a_new_status_archive(self):
        self.board(self.rows([28, 27, 29, 26]) + ["| 🔴 | **Waiting** | Bob | — |"])
        self.commit_all()
        self.write(f"{ENTITY}/data/x.md", "touch\n")
        self.commit_all("touch")
        self.close("commit")
        board = self.read(f"{ENTITY}/status.md")
        self.assertNotIn("26.09", board)
        self.assertIn("Waiting", board, "a blocked row never ages")
        archive = self.read(f"{ENTITY}/status_archive.md")
        self.assertIn("# ALPHA — Status archive", archive)
        self.assertIn("## 2026-09", archive)
        self.assertIn("Thing of 26.09", archive)
        self.assertIn("| State | Item | Waiting on | Note |", archive)
        self.assertIn("1 oldest closed row(s) aged", self.log()[0])

    def test_months_newest_first_in_an_existing_archive(self):
        self.board(["| 🟢 | **A** (2026-09-03) | — | — |", "| 🟢 | **B** (2026-09-02) | — | — |",
                    "| 🟢 | **F** (2026-09-01) | — | — |",
                    "| 🟢 | **C** (2026-08-30) | — | — |", "| 🟢 | **D** (2026-07-10) | — | — |",
                    "| 🟢 | **E** (2026-07-09) | — | — |"])
        self.write(f"{ENTITY}/status_archive.md",
                   "# ALPHA — Status archive\n\nintro\n\n_Last updated: 2026-08-01._\n\n## 2026-08\n\n"
                   "| State | Item | Waiting on | Note |\n|:---:|---|---|---|\n| 🟢 | **Z** (2026-08-01) | — | — |\n")
        self.commit_all()
        self.write(f"{ENTITY}/data/x.md", "touch\n")
        self.commit_all("touch")
        self.close("commit")
        archive = self.read(f"{ENTITY}/status_archive.md")
        self.assertLess(archive.index("## 2026-08"), archive.index("## 2026-07"))
        self.assertLess(archive.index("**C**"), archive.index("**Z**"))
        self.assertLess(archive.index("**D**"), archive.index("**E**"))
        self.assertIn("_Last updated: 2026-10-01._", archive)

    def test_undated_rows_age_from_the_bottom(self):
        self.board([f"| 🟢 | **Row {n}** | — | — |" for n in "ABCDE"])
        self.commit_all()
        self.write(f"{ENTITY}/data/x.md", "touch\n")
        self.commit_all("touch")
        self.close("commit")
        board = self.read(f"{ENTITY}/status.md")
        self.assertIn("Row C", board)
        self.assertNotIn("Row D", board)
        self.assertIn("Row E", self.read(f"{ENTITY}/status_archive.md"))


class StandDown(Repo):
    def setUp(self):
        super().setUp()
        self.board()
        self.commit_all()
        self.close_task_and_commit("first", "TST-1")
        self.before = self.log()

    def assert_nothing(self):
        self.assertEqual(self.log(), self.before)
        self.assertTrue((self.root / ENTITY / "tasks/first.md").exists())

    def test_own_commit(self):
        os.environ["CLOSE_PASS_ACTIVE"] = "1"
        self.close("commit")
        self.assert_nothing()

    def test_switched_off(self):
        os.environ["CLOSE_PASS_OFF"] = "1"
        self.close("commit")
        self.assert_nothing()

    def test_rebase_in_progress(self):
        (self.root / ".git" / "rebase-merge").mkdir()
        self.close("commit")
        self.assert_nothing()

    def test_detached_head(self):
        run(["git", "checkout", "-q", "--detach"], self.root)
        self.close("commit")
        self.assert_nothing()

    def test_merge_commit(self):
        run(["git", "checkout", "-q", "-b", "side", "HEAD~1"], self.root)
        self.write("other.txt", "x\n")
        self.commit_all("side")
        run(["git", "checkout", "-q", "main"], self.root)
        run(["git", "merge", "-q", "--no-edit", "side"], self.root)
        self.before = self.log()
        self.close("commit")
        self.assert_nothing()


class Failure(Repo):
    def test_a_refused_commit_puts_everything_back(self):
        self.board()
        self.task("first", "TST-1")
        self.write(f"{ENTITY}/data/notes.md", "See [the task](../tasks/first.md).\n")
        self.commit_all()
        self.close_task_and_commit("first", "TST-1")
        hook = self.write(".git/hooks/pre-commit", "#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        before = self.log()
        report = self.close("commit", expect=1)
        self.assertIn("everything put back", report)
        self.assertEqual(self.log(), before)
        self.assertEqual(self.status(), "")
        self.assertTrue((self.root / ENTITY / "tasks/first.md").exists())
        self.assertFalse((self.root / ENTITY / "tasks/_archive").exists())

    def test_a_lock_held_through_the_pass_puts_everything_back(self):
        """The incident of 04.10: another session held the index lock, the first `git mv`
        failed after the successor was written — the git error is reported, and the
        successor and the archive directory are gone."""
        self.write("tools/tasks/close.yaml", "index_lock_wait_seconds: 0\n")
        self.board()
        self.task("review", "TST-1", extra="repeat: monthly\ndue: 2026-09-30\n")
        self.commit_all()
        self.close_task_and_commit("review", "TST-1", extra="repeat: monthly\ndue: 2026-09-30\n")
        before = self.log()
        lock = self.root / ".git" / "index.lock"
        lock.write_text("", encoding="utf-8")
        try:
            report = self.close("--config", "tools/tasks/close.yaml", "commit", expect=1)
        finally:
            lock.unlink()
        self.assertIn("not closed, everything put back — git mv", report)
        self.assertEqual(self.log(), before)
        self.assertEqual(self.status(), "")
        self.assertTrue((self.root / ENTITY / "tasks/review.md").exists())
        self.assertFalse((self.root / ENTITY / "tasks/_archive").exists())

    def test_a_failed_move_puts_the_earlier_moves_back(self):
        self.board()
        self.task("first", "TST-1")
        self.task("second", "TST-2")
        self.commit_all()
        self.task("first", "TST-1", status="done", closed="2026-09-30")
        self.task("second", "TST-2", status="done", closed="2026-09-30")
        self.commit_all("close both")
        before = self.log()
        real, moves = close.git, []

        def second_move_fails(root, *args, **kwargs):
            if args[:1] == ("mv",):
                moves.append(args)
                if len(moves) == 2:
                    raise close.GitError("mv --", "fatal: refused by the test")
            return real(root, *args, **kwargs)

        with mock.patch.object(close, "git", second_move_fails):
            report = self.close("commit", expect=1)
        self.assertEqual(len(moves), 2, "the first move went through")
        self.assertIn("not closed, everything put back — git mv --: fatal: refused by the test", report)
        self.assertEqual(self.log(), before)
        self.assertEqual(self.status(), "")
        self.assertTrue((self.root / ENTITY / "tasks/first.md").exists())
        self.assertTrue((self.root / ENTITY / "tasks/second.md").exists())
        self.assertFalse((self.root / ENTITY / "tasks/_archive").exists())


class NameTakenInArchive(Repo):
    """20.11: a task that recurs by title — the weekly decision on folding lessons into a skill
    — had the file name of a task archived weeks before. `git mv` refused the move ("destination
    exists"), the pass put the whole entity back, and did so again at every commit there, so
    the tasks closed beside it stayed in place too. A taken name now sends the task into the
    archive under its id, and its links follow it there — not to the other task of that name."""

    def setUp(self):
        super().setUp()
        self.board()
        self.write(f"{ENTITY}/tasks/_archive/first.md",
                   "---\nid: TST-9\ntitle: \"Old task of the same name\"\nowner: alice\nstatus: done\n"
                   "priority: normal\ncreated: 2026-08-01\nclosed: 2026-08-15\n---\n\nOld body.\n")
        self.task("first", "TST-1")
        self.task("second", "TST-2")
        self.write(f"{ENTITY}/data/notes.md",
                   "See [the task](../tasks/first.md) and [the other](../tasks/second.md).\n")
        self.write("tools/README.md", "See [it](../context/projects/ALPHA/tasks/first.md).\n")

    def close_both(self):
        self.commit_all()
        self.task("first", "TST-1", status="done", closed="2026-09-30")
        self.task("second", "TST-2", status="done", closed="2026-09-30")
        self.commit_all("close both")

    def test_the_task_goes_into_the_archive_under_its_id_beside_the_others(self):
        self.close_both()
        report = self.close("commit")
        files = self.head_files()
        self.assertIn(f"{ENTITY}/tasks/_archive/first-tst-1.md", files)
        self.assertIn(f"{ENTITY}/tasks/_archive/second.md", files, "the task beside it is archived too")
        self.assertNotIn(f"{ENTITY}/tasks/first.md", files)
        self.assertNotIn(f"{ENTITY}/tasks/second.md", files)
        self.assertIn("id: TST-9", self.read(f"{ENTITY}/tasks/_archive/first.md"),
                      "the old task keeps its name and its text")
        self.assertIn("id: TST-1", self.read(f"{ENTITY}/tasks/_archive/first-tst-1.md"))
        self.assertIn("under a new name", report)
        self.assertIn("TST-1 → first-tst-1.md", report)
        archive_commit = run(["git", "log", "-1", "--format=%B", "HEAD~1"], self.root).stdout
        self.assertTrue(archive_commit.startswith("docs(ALPHA):"), archive_commit)
        self.assertIn("TST-1 → first-tst-1.md", archive_commit, "the commit says it too")
        self.assertEqual(self.status(), "")

    def test_links_follow_the_task_to_its_new_name_not_to_the_old_task(self):
        self.close_both()
        self.close("commit")
        notes = self.read(f"{ENTITY}/data/notes.md")
        self.assertIn("[the task](../tasks/_archive/first-tst-1.md)", notes)
        self.assertIn("[the other](../tasks/_archive/second.md)", notes)
        self.assertIn("ALPHA/tasks/_archive/first-tst-1.md", self.read("tools/README.md"),
                      "a link outside the entity follows it too")
        board = self.read(f"{ENTITY}/status.md")
        self.assertIn("[task](tasks/_archive/first-tst-1.md)", board)
        self.assertIn("[task](tasks/_archive/second.md)", board)
        self.assertEqual(self.status(), "")

    def test_a_link_left_dead_is_not_led_to_the_old_task_by_a_later_pass(self):
        """A link in a file somebody is editing keeps its dead target through the pass; the
        next pass must not take the old task of that name for the place it went."""
        self.close_both()
        with open(self.root / "tools/README.md", "a", encoding="utf-8") as fh:
            fh.write("Work in progress.\n")
        self.close("commit")
        run(["git", "add", "tools/README.md"], self.root)
        run(["git", "commit", "-q", "-m", "somebody's work"], self.root)
        self.task("third", "TST-3", status="done", closed="2026-09-30")
        run(["git", "add", "-A"], self.root)
        run(["git", "commit", "-q", "-m", "close TST-3"], self.root)
        self.close("commit")
        readme = self.read("tools/README.md")
        self.assertNotIn("_archive/first.md", readme, "never the other task of that name")
        self.assertIn("ALPHA/tasks/first.md", readme, "dead and reported, for somebody to decide")

    def test_both_names_taken_leaves_that_task_and_archives_the_rest(self):
        self.write(f"{ENTITY}/tasks/_archive/first-tst-1.md", "Something else.\n")
        self.close_both()
        report = self.close("commit")
        files = self.head_files()
        self.assertIn(f"{ENTITY}/tasks/first.md", files, "left in place")
        self.assertIn(f"{ENTITY}/tasks/_archive/second.md", files, "the others are archived")
        self.assertEqual(self.read(f"{ENTITY}/tasks/_archive/first-tst-1.md"), "Something else.\n")
        self.assertIn("first-tst-1.md", report)
        self.assertIn("TST-1", report)
        self.assertEqual(self.status(), "")

    def test_a_dry_run_names_the_new_name(self):
        self.close_both()
        report = self.close("commit", "--dry-run")
        self.assertIn("TST-1 → first-tst-1.md", report)
        self.assertIn(f"{ENTITY}/tasks/first.md", self.head_files(), "nothing moved")


class IndexLock(Repo):
    """Several sessions commit in one working tree: another one's commit holds the index lock
    for as long as its pre-commit hook runs. The other session finishes while the pass sleeps:
    its first sleep removes the lock, so the case does not hang on a clock."""

    def setUp(self):
        super().setUp()
        self.lock = self.root / ".git" / "index.lock"
        self.sleeps = []

        def other_session_finishes(seconds):
            self.sleeps.append(seconds)
            self.lock.unlink(missing_ok=True)

        patcher = mock.patch.object(close.time, "sleep", other_session_finishes)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_pass_waits_for_a_lock_another_session_holds(self):
        self.board()
        self.close_task_and_commit("first", "TST-1")
        self.lock.write_text("", encoding="utf-8")
        self.close("commit")
        self.assertEqual(len(self.sleeps), 1)
        self.assertIn(f"{ENTITY}/tasks/_archive/first.md", self.head_files())
        self.assertEqual(self.status(), "")

    def test_a_lock_taken_mid_pass_is_waited_out_before_putting_back(self):
        self.board()
        self.task("first", "TST-1")
        self.task("second", "TST-2")
        self.commit_all()
        self.task("first", "TST-1", status="done", closed="2026-09-30")
        self.task("second", "TST-2", status="done", closed="2026-09-30")
        self.commit_all("close both")
        before = self.log()
        real, moves = close.git, []

        def lock_before_second_move(root, *args, **kwargs):
            if args[:1] == ("mv",):
                moves.append(args)
                if len(moves) == 2:
                    self.lock.write_text("", encoding="utf-8")
            return real(root, *args, **kwargs)

        with mock.patch.object(close, "git", lock_before_second_move):
            report = self.close("commit", expect=1)
        self.assertEqual(len(self.sleeps), 1, "putting back waited for the lock")
        self.assertIn("not closed, everything put back — git mv", report)
        self.assertEqual(self.log(), before)
        self.assertEqual(self.status(), "")
        self.assertTrue((self.root / ENTITY / "tasks/first.md").exists())
        self.assertTrue((self.root / ENTITY / "tasks/second.md").exists())
        self.assertFalse((self.root / ENTITY / "tasks/_archive").exists())


class LockPastTheWait(Repo):
    """The incidents of 07.10 and 08.10: another session took the index lock after the pass
    had moved the task and repointed the links, and held it for longer than the pass waits.
    The pass reported everything put back, and left the move staged, the task file on disk
    nowhere, and the links repointed and uncommitted.

    The clock is the test's: a sleep moves it on, and the other session lets go of the lock
    once it has held it for `self.hold` seconds (never, when None)."""

    TOUCHED = [f"{ENTITY}/tasks/first.md", f"{ENTITY}/tasks/_archive/first.md",
               f"{ENTITY}/data/notes.md", f"{ENTITY}/status.md",
               "context/projects/BETA/data/x.md", "outputs/business/report.md"]

    def setUp(self):
        super().setUp()
        self.lock = self.root / ".git" / "index.lock"
        self.now, self.taken_at, self.hold = 1000.0, None, None

        def sleep(seconds):
            self.now += seconds
            if (self.taken_at is not None and self.hold is not None
                    and self.now - self.taken_at >= self.hold):
                self.lock.unlink(missing_ok=True)

        for name, fake in (("sleep", sleep), ("monotonic", lambda: self.now)):
            patcher = mock.patch.object(close.time, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(lambda: self.lock.unlink(missing_ok=True))
        self.board(["| 🟢 | **Old thing** | — | — |"])
        self.task("first", "TST-1")
        self.write(f"{ENTITY}/data/notes.md", "See [the task](../tasks/first.md).\n")
        self.write("context/projects/BETA/status.md", "# BETA\n")
        self.write("context/projects/BETA/data/x.md", "See [it](../../ALPHA/tasks/first.md).\n")
        self.write("outputs/business/report.md",
                   "See [it](../../context/projects/ALPHA/tasks/first.md).\n")
        self.commit_all()
        self.close_task_and_commit("first", "TST-1")

    def take_lock_at(self, when):
        """Run the pass with the other session taking the lock just before the git call
        `when` picks out."""
        real = close.git

        def other_session(root, *args, **kwargs):
            if self.taken_at is None and when(args):
                self.lock.write_text("", encoding="utf-8")
                self.taken_at = self.now
            return real(root, *args, **kwargs)

        return mock.patch.object(close, "git", other_session)

    def head(self, rel) -> str | None:
        done = run(["git", "show", f"HEAD:{rel}"], self.root, check=False)
        return done.stdout if done.returncode == 0 else None

    def assert_disk_as_head(self, rels):
        for rel in rels:
            path = self.root / rel
            want = self.head(rel)
            if want is None:
                self.assertFalse(path.exists(), f"{rel} is not in HEAD and stays on disk")
            else:
                self.assertTrue(path.exists(), f"{rel} is gone from disk")
                self.assertEqual(self.read(rel), want, f"{rel} differs from HEAD on disk")

    def index_off_head(self, rels) -> list[str]:
        return run(["git", "diff", "--cached", "--no-renames", "--name-only", "HEAD", "--", *rels],
                   self.root).stdout.split()

    def repair_command(self, report) -> str:
        self.assertIn("repair with: ", report)
        return report.split("repair with: ", 1)[1].splitlines()[0]

    def test_a_lock_let_go_while_putting_back_puts_everything_back(self):
        self.hold = 30          # past the 10 s the pass waits before writing
        before = self.log()
        with self.take_lock_at(lambda args: args[:1] == ("add",)):
            report = self.close("commit", expect=1)
        self.assertIn("not closed, everything put back — git add", report)
        self.assertEqual(self.log(), before)
        self.assertTrue((self.root / ENTITY / "tasks/first.md").exists(), "the task file is on disk")
        self.assertFalse((self.root / ENTITY / "tasks/_archive").exists())
        self.assert_disk_as_head(self.TOUCHED)
        self.assertEqual(self.index_off_head(self.TOUCHED), [])
        self.assertEqual(self.status(), "")

    def test_a_lock_held_through_putting_back_is_reported_with_the_repair(self):
        before = self.log()
        with self.take_lock_at(lambda args: args[:1] == ("add",)):
            report = self.close("commit", expect=3)
        self.assertNotIn("everything put back", report)
        self.assertIn("not closed, and only partly put back — git add", report)
        self.assertEqual(self.log(), before)
        self.assertTrue((self.root / ENTITY / "tasks/first.md").exists(), "the task file is on disk")
        self.assertFalse((self.root / ENTITY / "tasks/_archive/first.md").exists())
        self.assert_disk_as_head(self.TOUCHED)
        left = self.index_off_head(self.TOUCHED)
        self.assertEqual(sorted(left), [f"{ENTITY}/tasks/_archive/first.md", f"{ENTITY}/tasks/first.md"])
        for rel in left:
            self.assertIn(rel, report)
        command = self.repair_command(report)
        self.assertIn("git reset -q HEAD --", command)
        self.lock.unlink()
        run(["sh", "-c", command], self.root)
        self.assertEqual(self.index_off_head(self.TOUCHED), [])
        self.assert_disk_as_head(self.TOUCHED)
        self.assertEqual(self.status(), "")

    def test_a_refused_commit_of_links_outside_the_entity_says_what_is_left(self):
        outside = "context/projects/BETA/data/x.md"
        with self.take_lock_at(lambda args: args[:1] == ("commit",) and outside in args):
            report = self.close("commit", expect=3)
        self.assertTrue(self.log()[0].startswith("docs(ALPHA):"), "the archive commit went in")
        self.assertIn(f"{ENTITY}/tasks/_archive/first.md", self.head_files())
        self.assert_disk_as_head([outside, "outputs/business/report.md"])
        beta = [l for l in report.splitlines() if l.startswith("  BETA:")]
        self.assertEqual(len(beta), 1, report)
        self.assertNotIn("back as HEAD has them", beta[0])
        self.assertIn(outside, beta[0])
        repo = [l for l in report.splitlines() if l.startswith("  repo:")]
        self.assertEqual(len(repo), 1, report)
        self.assertIn("back as HEAD has them", repo[0], "its add was refused, nothing was staged")
        self.assertEqual(self.index_off_head([outside]), [outside])
        self.lock.unlink()
        run(["sh", "-c", self.repair_command(beta[0])], self.root)
        self.assertEqual(self.status(), "")

    def test_a_lock_held_through_putting_back_keeps_somebodys_text_out_of_the_repair(self):
        """Both at once: another session wrote into the board while the commit ran, and holds
        the lock through putting back. The board keeps its text, the task file is back, and
        the repair command resets only the index — it checks nothing out over the board."""
        board = f"{ENTITY}/status.md"
        real = close.git

        def write_then_lock(root, *args, **kwargs):
            if self.taken_at is None and args[:1] == ("add",):
                with open(self.root / board, "a", encoding="utf-8") as fh:
                    fh.write("Work in progress.\n")
                self.lock.write_text("", encoding="utf-8")
                self.taken_at = self.now
            return real(root, *args, **kwargs)

        with mock.patch.object(close, "git", write_then_lock):
            report = self.close("commit", expect=3)
        self.assertIn("Work in progress", self.read(board), "a refused commit wipes nobody's text")
        self.assertIn("somebody else", report)
        self.assertTrue((self.root / ENTITY / "tasks/first.md").exists(), "the task file is on disk")
        self.assertFalse((self.root / ENTITY / "tasks/_archive/first.md").exists())
        self.assert_disk_as_head([p for p in self.TOUCHED if p != board])
        command = self.repair_command(report)
        self.assertNotIn("checkout", command)
        self.lock.unlink()
        run(["sh", "-c", command], self.root)
        self.assertIn("Work in progress", self.read(board), "the repair wipes nobody's text either")
        self.assertEqual(self.status().strip(), f"M {board}")


class Hook(Repo):
    def test_post_commit_hook_after_a_commit_naming_its_paths(self):
        """The real moment: git runs the hook, for `git commit -- <paths>`, with another
        session's staged change in the index that must stay staged and uncommitted."""
        self.board()
        self.task("first", "TST-1")
        self.write("unrelated.txt", "a\n")
        self.commit_all()
        script = HERE / "close.py"
        hook = self.write(".git/hooks/post-commit",
                          f"#!/bin/sh\n\"{sys.executable}\" \"{script}\" --schema tools/tasks/schema.yaml "
                          f"--config \"{NEUTRAL_CLOSE}\" "
                          f"--today {TODAY} commit\n")
        hook.chmod(0o755)
        self.write("unrelated.txt", "staged by somebody else\n")
        run(["git", "add", "unrelated.txt"], self.root)
        self.task("first", "TST-1", status="done", closed="2026-09-30")
        done = run(["git", "commit", "-m", "close TST-1", "--", f"{ENTITY}/tasks/first.md"], self.root)
        self.assertIn("Close pass", done.stderr)
        self.assertEqual(self.log()[1], "close TST-1")
        self.assertTrue(self.log()[0].startswith("docs(ALPHA):"))
        self.assertEqual(self.status().strip(), "M  unrelated.txt")
        self.assertIn(f"{ENTITY}/tasks/_archive/first.md", self.head_files())


class Pending(Repo):
    def test_json_for_the_heartbeat(self):
        self.board()
        self.task("first", "TST-1", status="done", closed="2026-09-25")
        self.task("second", "TST-2")
        self.commit_all()
        out = self.close("pending", "--json", "--threshold-days", "3")
        payload = json.loads(out)
        self.assertEqual(payload["value"], 1)
        self.assertEqual(payload["items"], [{"name": "ALPHA", "days": 6}])
        self.assertEqual(payload["details"]["entities"][0]["tasks"], ["TST-1"])

    def test_nothing_pending(self):
        self.board()
        self.commit_all()
        self.assertIn("Nothing waits", self.close("pending"))


class PlainSuccessor(Repo):
    """`successor: {name: plain}` in the task contract — the successor takes its predecessor's
    name, in a commit of its own after the archive commit (change skille-fundamentu-dla-instancji, D1)."""

    REPEAT = "repeat: monthly\ndue: 2026-09-30\nstage: ready\n"

    def setUp(self):
        super().setUp()
        schema = yaml.safe_load(self.read("tools/tasks/schema.yaml"))
        schema["optional_fields"] = list(schema["optional_fields"]) + ["stage"]
        schema["successor"] = {"name": "plain", "reset": ["stage"]}
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(schema, allow_unicode=True))

    def first_cycle(self, closed="2026-09-30", hook=None):
        self.board()
        self.task("review", "TST-1", extra=self.REPEAT)
        self.commit_all()
        self.close_task_and_commit("review", "TST-1", closed=closed, extra=self.REPEAT)
        if hook:
            self.write(".git/hooks/pre-commit", hook).chmod(0o755)
        return self.close("commit")

    # A pre-commit hook that refuses the commit adding the successor, and nothing else.
    REFUSE_SUCCESSOR = ("#!/bin/sh\nif git diff --cached --no-renames --name-status | "
                        "grep -q '^A.*/tasks/review\\.md$'; then exit 1; fi\n")

    def test_the_move_and_the_successor_are_two_commits(self):
        self.first_cycle()
        log = self.log()
        self.assertIn("next occurrence opened (TST-2)", log[0])
        self.assertIn("TST-1", log[1])
        live = self.read(f"{ENTITY}/tasks/review.md")
        self.assertIn("id: TST-2", live)
        self.assertNotIn("stage: ready", live, "the contract resets `stage`")
        self.assertIn("id: TST-1", self.read(f"{ENTITY}/tasks/_archive/review.md"))
        history = run(["git", "log", "--follow", "--name-status", "--format=%s", "--",
                       f"{ENTITY}/tasks/_archive/review.md"], self.root).stdout
        self.assertRegex(history, rf"R\d+\s+{ENTITY}/tasks/review\.md\s+{ENTITY}/tasks/_archive/review\.md",
                         "the closed occurrence's history follows it into the archive")
        self.assertEqual(self.status(), "")

    def test_the_second_cycle_keeps_the_name_and_gets_its_board_row(self):
        self.first_cycle()
        self.close_task_and_commit("review", "TST-2", closed="2026-10-01", extra=self.REPEAT)
        self.close("commit")
        self.assertIn("id: TST-3", self.read(f"{ENTITY}/tasks/review.md"))
        self.assertIn("id: TST-2", self.read(f"{ENTITY}/tasks/_archive/review-tst-2.md"))
        board = self.read(f"{ENTITY}/status.md")
        self.assertIn("TST-1", board)
        self.assertIn("TST-2", board, "a row of an earlier occurrence links to the same name, not to this one")

    def test_a_link_left_unrepointed_holds_the_successor_back(self):
        self.board()
        self.task("review", "TST-1", extra=self.REPEAT)
        self.write("notes/plan.md", f"See [review](../{ENTITY}/tasks/review.md).\n")
        self.commit_all()
        self.write("notes/plan.md", f"See [review](../{ENTITY}/tasks/review.md).\nWork in progress.\n")
        self.task("review", "TST-1", status="done", closed="2026-09-30", extra=self.REPEAT)
        run(["git", "add", "--", ENTITY], self.root)
        run(["git", "commit", "-q", "-m", "close TST-1", "--", ENTITY], self.root)
        report = self.close("commit")
        self.assertIn("held back", report)
        self.assertIn("notes/plan.md", report)
        self.assertFalse((self.root / ENTITY / "tasks" / "review.md").exists(),
                         "the link would lead to the new occurrence for good")
        self.assertIn("TST-1", self.close("pending"))

    def test_a_refused_successor_commit_leaves_nothing_and_says_so(self):
        report = self.first_cycle(hook=self.REFUSE_SUCCESSOR)
        self.assertIn("ERROR", report)
        self.assertIn(f"tools/py tools/tasks/successor.py {ENTITY}/tasks/_archive/review.md", report)
        self.assertFalse((self.root / ENTITY / "tasks" / "review.md").exists())
        self.assertIn(f"{ENTITY}/tasks/_archive/review.md", self.head_files(), "the archive commit stands")
        self.assertEqual(self.status(), "")
        pending = json.loads(self.close("pending", "--json"))
        self.assertEqual(pending["details"]["entities"][0]["series"][0]["id"], "TST-1")
        self.assertEqual(pending["value"], 1)

    def test_a_run_by_hand_after_the_refusal_opens_it(self):
        self.first_cycle(hook=self.REFUSE_SUCCESSOR)
        (self.root / ".git" / "hooks" / "pre-commit").unlink()
        import successor
        self.assertEqual(successor.main([str(self.root / ENTITY / "tasks" / "_archive" / "review.md"),
                                         "--root", str(self.root), "--schema",
                                         str(self.root / "tools" / "tasks" / "schema.yaml"),
                                         "--today", TODAY]), 0)
        self.assertIn("id: TST-2", self.read(f"{ENTITY}/tasks/review.md"))


class BrokenSeries(Repo):
    """`close.py pending` names a recurring series closed lately with no live occurrence."""

    def archived(self, slug, tid, closed, extra="", title=None):
        path = self.task(f"_archive/{slug}", tid, status="done", closed=closed, extra=extra)
        if title:
            path.write_text(path.read_text(encoding="utf-8").replace(f'"Task {tid}"', f'"{title}"'),
                            encoding="utf-8")
        return path

    def test_an_archived_occurrence_without_a_live_one_is_named(self):
        self.board()
        self.archived("review", "TST-1", "2026-09-20", "repeat: monthly\n", title="Review")
        self.commit_all()
        payload = json.loads(self.close("pending", "--json"))
        self.assertEqual(payload["details"]["entities"][0]["series"],
                         [{"id": "TST-1", "path": f"{ENTITY}/tasks/_archive/review.md"}])
        self.assertIn("successor.py", self.close("pending"))

    def test_a_series_ended_by_clearing_repeat_is_not_named(self):
        self.board()
        self.archived("review", "TST-1", "2026-09-10", "repeat: monthly\n", title="Review")
        self.archived("review-tst-2", "TST-2", "2026-09-25", title="Review")
        self.commit_all()
        self.assertIn("Nothing waits", self.close("pending"))

    def test_a_live_occurrence_or_an_old_closing_is_not_named(self):
        self.board()
        self.archived("review", "TST-1", "2026-09-20", "repeat: monthly\n", title="Review")
        self.archived("check", "TST-3", "2026-07-01", "repeat: monthly\n", title="Check")
        live = self.task("review-next", "TST-2", extra="repeat: monthly\n")
        live.write_text(live.read_text(encoding="utf-8").replace('"Task TST-2"', '"Review"'), encoding="utf-8")
        self.commit_all()
        self.assertIn("Nothing waits", self.close("pending"))


    def test_a_retitled_successor_under_a_cycle_name_continues_the_series(self):
        self.board()
        self.archived("review-2026-09", "TST-1", "2026-09-20", "repeat: monthly\n", title="Review")
        live = self.task("review-2026-10", "TST-2", extra="repeat: monthly\n")
        live.write_text(live.read_text(encoding="utf-8").replace('"Task TST-2"', '"Monthly review"'),
                        encoding="utf-8")
        self.commit_all()
        self.assertIn("Nothing waits", self.close("pending"))


class SeriesWithCycleNames(Repo):
    """Two closings in a row of one series under the default successor names, a cycle suffix each:
    every occurrence goes into the archive under its own name, gets its closed row, and the series
    goes on after each closing."""

    def repeat(self, due):
        return f"repeat: monthly\ndue: {due}\n"

    def live(self) -> list[str]:
        return sorted(f for f in self.head_files()
                      if f.startswith(f"{ENTITY}/tasks/") and "/_archive/" not in f)

    def test_two_closings_keep_two_archived_occurrences_two_rows_and_a_live_one(self):
        self.board()
        self.task("review", "TST-1", extra=self.repeat("2026-09-30"))
        self.commit_all()
        self.close_task_and_commit("review", "TST-1", closed="2026-09-30", extra=self.repeat("2026-09-30"))
        self.close("commit")
        [first_successor] = self.live()
        self.assertTrue(first_successor.endswith("/review-2026-10.md"), first_successor)
        self.assertIn("id: TST-2", self.read(first_successor))

        self.close_task_and_commit("review-2026-10", "TST-2", closed="2026-10-01",
                                   extra=self.repeat("2026-10-31"))
        self.close("commit")
        files = self.head_files()
        self.assertIn(f"{ENTITY}/tasks/_archive/review.md", files)
        self.assertIn(f"{ENTITY}/tasks/_archive/review-2026-10.md", files)
        self.assertIn("id: TST-1", self.read(f"{ENTITY}/tasks/_archive/review.md"))
        self.assertIn("id: TST-2", self.read(f"{ENTITY}/tasks/_archive/review-2026-10.md"))
        [second_successor] = self.live()
        self.assertTrue(second_successor.endswith("/review-2026-11.md"), second_successor)
        self.assertIn("id: TST-3", self.read(second_successor))
        board = self.read(f"{ENTITY}/status.md")
        rows = [l for l in board.splitlines() if l.startswith("| 🟢")]
        self.assertEqual(len(rows), 2, board)
        self.assertIn("tasks/_archive/review.md", "".join(r for r in rows if "TST-1" in r))
        self.assertIn("tasks/_archive/review-2026-10.md", "".join(r for r in rows if "TST-2" in r))
        self.assertEqual(self.status(), "")


COLUMNS_BOARD = """# ALPHA — Status

> **Last updated:** 2026-09-20

| Topic | Status | ref | Date | Next step |
|---|:---:|---|---|---|
{rows}

## Tasks

<!-- AUTO:START -->
| ID | State | Task | Owner | Start | Due |
|---|:---:|---|---|---|---|
<!-- AUTO:END -->
"""


class StatusColumns(Repo):
    """A contract with `status_columns` (D6) — the state in cell 1, the topic in cell 0: the pass
    reads and writes a closed row by the one rule of board_rows, and dates it by the linked task's
    `closed`, the date column, the state cell — never a date in the topic."""

    def setUp(self):
        super().setUp()
        schema = yaml.safe_load(self.read("tools/tasks/schema.yaml"))
        schema["status_columns"] = {"state": 1, "topic": 0, "waiting_on": 4}
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(schema, allow_unicode=True))

    def columns_board(self, rows):
        return self.write(f"{ENTITY}/status.md", COLUMNS_BOARD.format(rows="\n".join(rows)))

    def board_rows(self) -> list[list[str]]:
        return [close.cells(l) for l in self.read(f"{ENTITY}/status.md").splitlines()
                if l.startswith("|") and "🟢" in l]

    def touch(self):
        self.write(f"{ENTITY}/data/x.md", "touch\n")
        self.commit_all("touch")

    def test_a_closing_writes_the_mark_into_the_state_cell(self):
        self.columns_board([])
        self.close_task_and_commit("first", "TST-1")
        self.close("commit")
        [row] = self.board_rows()
        self.assertEqual(row[1], "🟢")
        self.assertIn("TST-1", row[0])
        self.assertIn("[task](tasks/_archive/first.md)", row[0], "no link column: the link goes with the topic")
        self.assertEqual(row[3], "2026-09-30")
        self.assertEqual(row[2], "—")

    def test_a_row_naming_the_task_by_a_backtick_path_is_not_written_again(self):
        self.columns_board(["| Shipped the thing | 🟢 DONE | `tasks/first.md` | 2026-09-30 | — |"])
        self.close_task_and_commit("first", "TST-1")
        self.close("commit")
        self.assertEqual(len(self.board_rows()), 1, self.read(f"{ENTITY}/status.md"))
        self.assertIn(f"{ENTITY}/tasks/_archive/first.md", self.head_files())

    def test_the_oldest_by_the_date_column_go_never_by_a_date_in_the_topic(self):
        self.columns_board(["| A, client deadline 2026-01-02 | 🟢 DONE | — | 2026-09-28 | — |",
                            "| B | 🟢 DONE | — | 2026-09-27 | — |",
                            "| C | 🟢 DONE | — | 2026-09-29 | — |",
                            "| D | 🟢 DONE | — | 2026-09-26 | — |",
                            "| E | 🟢 2026-09-25 | — | — | — |",
                            "| Waiting | 🔴 | — | — | Bob |"])
        self.commit_all()
        self.touch()
        self.close("commit")
        board = self.read(f"{ENTITY}/status.md")
        for kept in ("| A, client", "| B |", "| C |", "Waiting"):
            self.assertIn(kept, board)
        archive = self.read(f"{ENTITY}/status_archive.md")
        self.assertIn("| D |", archive)
        self.assertIn("| E |", archive)
        self.assertIn("## 2026-09", archive)
        self.assertIn("| Topic | Status | ref | Date | Next step |", archive)

    def test_closed_of_the_linked_task_comes_before_the_date_column(self):
        self.task("_archive/old", "TST-9", status="done", closed="2026-08-01")
        self.columns_board(["| F | 🟢 DONE | `tasks/_archive/old.md` | 2026-09-30 | — |",
                            "| G | 🟢 DONE | — | 2026-09-28 | — |",
                            "| H | 🟢 DONE | — | 2026-09-27 | — |",
                            "| I | 🟢 DONE | — | 2026-09-29 | — |"])
        self.commit_all()
        self.touch()
        self.close("commit")
        self.assertNotIn("| F |", self.read(f"{ENTITY}/status.md"))
        archive = self.read(f"{ENTITY}/status_archive.md")
        self.assertIn("## 2026-08", archive, "the row is filed under its task's month")
        self.assertIn("| F |", archive)

    def test_pending_counts_the_same_rows_and_names_the_path(self):
        self.columns_board([f"| Row {n} | 🟢 DONE | — | 2026-09-2{n} | — |" for n in range(5)]
                           + ["| 🟢 not closed | 🔴 | — | — | Bob |"])
        self.commit_all()
        payload = json.loads(self.close("pending", "--json"))
        [entity] = payload["details"]["entities"]
        self.assertEqual(entity["surplus_rows"], 2)
        self.assertEqual(entity["path"], ENTITY)


SCOPE_FOUNDATION = """# Scopes

| Scope | Covers |
|---|---|
| `tools` | `tools/` — scripts |
| `notes` | `notes/` — notes |
"""

SCOPE_COMPANY = """# Scopes

## Commit Convention

| Kanoniczny scope | Dział | Folder | Odrzucone warianty z historii |
|---|---|---|---|
| `alpha-work` | — | `context/projects/ALPHA/` | — |

| Scope | Obejmuje |
|---|---|
| `outputs` | `outputs/` — analyses |
"""


class ScopeFromTable(Repo):
    """`scope_source: table` — the entity's scope from the table of commit scopes (D3)."""

    def setUp(self):
        super().setUp()
        own = yaml.safe_load(NEUTRAL_CLOSE.read_text(encoding="utf-8"))
        own["scope_source"] = "table"
        self.write("tools/tasks/close.yaml", yaml.safe_dump(own, allow_unicode=True))
        self.write("tools/commit-scopes.md", SCOPE_FOUNDATION)

    def closed_entity(self):
        self.board()
        self.task("first", "TST-1")
        self.write("notes/plan.md", f"See [first](../{ENTITY}/tasks/first.md).\n")
        self.commit_all()
        self.close_task_and_commit("first", "TST-1")
        return self.close("--config", "tools/tasks/close.yaml", "commit")

    def test_the_table_gives_the_entity_and_the_outside_file_their_scopes(self):
        self.write("company/data/zakresy-commitow.md", SCOPE_COMPANY)
        report = self.closed_entity()
        log = self.log()
        self.assertTrue(any(s.startswith("docs(alpha-work)") for s in log), log)
        self.assertTrue(any(s.startswith("docs(notes)") for s in log), log)
        self.assertNotIn("gives it no scope", report)

    def test_no_table_falls_back_to_the_folder_name_and_says_so(self):
        report = self.closed_entity()
        self.assertTrue(any(s.startswith("docs(ALPHA)") for s in self.log()), self.log())
        self.assertEqual(report.count("gives it no scope"), 1, report)


class DefaultLabels(unittest.TestCase):
    def test_a_settings_file_without_the_new_labels_still_reports(self):
        ctx = close.Ctx(root=Path("."), config={}, labels={}, today=close.date(2026, 10, 1),
                        schema_path=None, rows_kept=3)
        for key in close.DEFAULT_LABELS:
            self.assertTrue(ctx.label(key, scope="S", sha="abc", ids="T-1", reason="r", command="c",
                                      files="f", entity="E", name="N"))


class KnowledgeTask(Repo):
    @staticmethod
    def created(out: str) -> str:
        """The path on the `CREATED` line — warnings about the sources of numbers (D1) may come before it."""
        return next(line.split()[1] for line in out.splitlines() if line.startswith("CREATED"))

    def test_opens_a_valid_task_beside_the_source(self):
        self.board()
        self.close_task_and_commit("first", "TST-1")
        self.close("commit")
        out = self.close("knowledge-task", "--source", "TST-1", "--why", "The finding belongs in data/.")
        self.assertIn("CREATED", out)
        path = self.created(out)
        text = self.read(path)
        self.assertTrue(path.startswith(f"{ENTITY}/tasks/") and "/_archive/" not in path, path)
        self.assertIn("id: TST-2", text)
        self.assertIn("group: knowledge-transfer", text)
        self.assertIn("owner: alice", text)
        self.assertIn("[TST-1](_archive/first.md)", text)
        self.assertIn("The finding belongs in data/.", text)
        self.assertNotIn("start:", text)

    def test_unknown_source(self):
        self.board()
        self.commit_all()
        self.assertIn("no such task", self.close("knowledge-task", "--source", "TST-9", "--why", "x",
                                                 expect=2))

    def test_the_successor_and_the_knowledge_task_skip_a_number_on_another_branch(self):
        self.board()
        self.task("review", "TST-1", extra="repeat: monthly\ndue: 2026-09-30\n")
        self.commit_all()
        run(["git", "checkout", "-q", "-b", "side"], self.root)
        self.task("side", "TST-5")
        self.commit_all("a task on a side branch")
        run(["git", "checkout", "-q", "main"], self.root)
        self.close_task_and_commit("review", "TST-1", extra="repeat: monthly\ndue: 2026-09-30\n")
        self.close("commit")
        live = [f for f in self.head_files() if f.startswith(f"{ENTITY}/tasks/") and "/_archive/" not in f]
        self.assertEqual(len(live), 1, live)
        self.assertIn("id: TST-6", self.read(live[0]))
        out = self.close("knowledge-task", "--source", "TST-1", "--why", "The finding belongs in data/.")
        self.assertIn("id: TST-7", self.read(self.created(out)))


class LengthStandard(unittest.TestCase):
    """The texts the pass composes fit the length standard (D762, LABS-941): a commit title within
    its limit with the whole text in the body, and a closed row within its limit with the whole
    title left in the task it links to."""

    def setUp(self):
        config = close.load_config(NEUTRAL_CLOSE)
        self.ctx = close.Ctx(Path("."), config, config["labels"], close.date(2026, 10, 1), None, 15)
        self.module, self.settings = close.length_standard()
        self.assertIsNotNone(self.module, "the length standard is not found beside the pass")

    def test_a_short_message_is_one_paragraph(self):
        message = close.commit_message(self.ctx, "commit_message", scope="ALPHA", summary="1 closed task(s)")
        self.assertEqual(len(message), 1)

    def test_a_long_summary_gets_a_title_within_the_limit_and_the_whole_text_in_the_body(self):
        summary = "; ".join(f"part number {n} of the summary of this pass" for n in range(1, 9))
        message = close.commit_message(self.ctx, "commit_message", scope="ALPHA", summary=summary)
        title, body = message
        self.assertLessEqual(len(title), self.settings.limit(self.module.COMMIT_TITLE))
        self.assertTrue(title.endswith(self.module.ELLIPSIS))
        self.assertTrue(title.startswith("docs(ALPHA"))
        self.assertIn(summary, body)

    def row(self, title):
        header = ["State", "Item", "Waiting on", "Note"]
        task = {"id": "TST-1", "title": title, "closed": "2026-09-30"}
        return close.new_row(self.ctx, header, task, "tasks/_archive/first.md")

    def test_a_row_of_a_short_title_is_unchanged(self):
        row = self.row("Shipped the thing")
        self.assertIn("**Shipped the thing** — closed", row)
        self.assertNotIn(self.module.ELLIPSIS, row)

    def test_a_long_title_is_cut_in_the_row_so_that_the_row_fits(self):
        row = self.row("A very long title of a task closed long ago, " * 12)
        self.assertLessEqual(len(row), self.settings.limit(self.module.CLOSED_ROW))
        self.assertIn(self.module.ELLIPSIS, row)
        self.assertTrue(row.startswith("| 🟢 | **A very long title"))
        self.assertTrue(row.endswith("[task](tasks/_archive/first.md) |"))


if __name__ == "__main__":
    unittest.main()
