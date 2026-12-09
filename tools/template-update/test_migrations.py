"""Tests for the migrations of the client's files — run with `tools/py -m unittest tools/template-update/test_migrations.py`.

Two parts. The helper every migration is built on (`migrations/_migration.py`) on a small git repository; and the
update running a release's migrations, on the two real repositories `test_update.py` builds — a template and a
knowledge base made from it — where an old client repository goes to the new release and a second run changes
nothing. Nothing is mocked: the update clones, plans, runs the migration scripts and writes as it does for a user.
"""

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "migrations"))
import _migration  # noqa: E402
import update  # noqa: E402
import test_update  # noqa: E402 - the module, not its classes: a test class imported here would run twice
from test_update import git, lines_with  # noqa: E402

HELPER = (HERE / "migrations" / "_migration.py").read_text(encoding="utf-8")
MIGRATION_PATH = "tools/template-update/migrations/0001-things-in-english.py"

# A migration as a release ships one: the key `rzeczy` of a register becomes `things`, every value kept.
MIGRATION = r'''"""The register of things names its list `things`, not `rzeczy` — every value kept."""

from _migration import Change, Refused, main, read_text, tracked

FROM_RELEASE = "wydanie-2026-01-01"


def plan(root):
    for rel in tracked(root, "registry/*.yaml", "departments/*/registry/*.yaml"):
        text, newline = read_text(root, rel)
        old, new = "\nrzeczy:" in "\n" + text, "\nthings:" in "\n" + text
        if old and new:
            raise Refused(f"{rel}: both `rzeczy` and `things` — keep one and run the update again")
        if old:
            yield Change(rel, ("\n" + text).replace("\nrzeczy:", "\nthings:")[1:], "`rzeczy` → `things`", newline)


if __name__ == "__main__":
    raise SystemExit(main(plan))
'''

# The release's tool that reads the register — it takes only the new shape, as a release's tools do.
CHECKER = r'''import sys, pathlib
text = pathlib.Path(sys.argv[1], "registry/things.yaml").read_text(encoding="utf-8")
sys.exit("old shape: `rzeczy`" if "rzeczy:" in text else 0)
'''

OLD = "# My things.\nrzeczy:\n  - name: lamp  # the desk one\n  - name: chair\n"
NEW = "# My things.\nthings:\n  - name: lamp  # the desk one\n  - name: chair\n"


def printing(*changes):
    """A migration that prints the given result and does nothing else — the protocol without the helper."""
    return ("import json\nprint(json.dumps({'changes': [" +
            ", ".join(f"{{'path': {p!r}, 'note': ''}}" for p in changes) + "]}))\n")


class HelperTest(unittest.TestCase):
    """The helper on a git repository of its own."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name) / "repo"
        self.root.mkdir()
        git(self.root, "init", "-q", "-b", "main")
        for rel, data in {"registry/a.yaml": b"rzeczy: [1]\n", "registry/crlf.yaml": b"rzeczy: [2]\r\nx: 1\r\n",
                          "registry/new.yaml": b"things: [3]\n", "notes/old-name.md": b"note\n"}.items():
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.root / rel).write_bytes(data)
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "files")

    def tearDown(self):
        self.tmp.cleanup()

    def rename_keys(self, root):
        for rel in _migration.tracked(root, "registry/*.yaml"):
            text, newline = _migration.read_text(root, rel)
            yield _migration.Change(rel, text.replace("rzeczy:", "things:"), "renamed", newline)

    def run_main(self, plan, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = _migration.main(plan, [str(self.root), *args])
        return code, out.getvalue(), err.getvalue()

    def test_a_file_already_in_the_new_shape_is_no_change_and_line_endings_stay(self):
        code, out, _ = self.run_main(self.rename_keys)
        self.assertEqual(code, 0)
        self.assertEqual([c["path"] for c in json.loads(out)["changes"]], ["registry/a.yaml", "registry/crlf.yaml"])
        self.assertEqual((self.root / "registry/a.yaml").read_bytes(), b"rzeczy: [1]\n")  # dry run: nothing written
        code, out, _ = self.run_main(self.rename_keys, "--write")
        self.assertEqual(code, 0)
        self.assertEqual((self.root / "registry/a.yaml").read_bytes(), b"things: [1]\n")
        self.assertEqual((self.root / "registry/crlf.yaml").read_bytes(), b"things: [2]\r\nx: 1\r\n")
        self.assertEqual((self.root / "registry/new.yaml").read_bytes(), b"things: [3]\n")
        code, out, _ = self.run_main(self.rename_keys)
        self.assertEqual(json.loads(out), {"changes": []})

    def test_a_refusal_writes_nothing_even_after_a_planned_change(self):
        def plan(root):
            yield _migration.Change("registry/a.yaml", "things: [1]\n", "renamed")
            raise _migration.Refused("registry/new.yaml: a mixed file — fix it by hand")
        code, out, err = self.run_main(plan, "--write")
        self.assertEqual(code, 1)
        self.assertIn("a mixed file", err)
        self.assertEqual(out, "")
        self.assertEqual((self.root / "registry/a.yaml").read_bytes(), b"rzeczy: [1]\n")

    def test_a_rename_moves_the_file_once_and_refuses_when_both_exist(self):
        def plan(root):
            yield _migration.Rename("notes/old-name.md", "notes/new-name.md", "English name")
        code, out, _ = self.run_main(plan, "--write")
        self.assertEqual(code, 0)
        self.assertEqual([c["path"] for c in json.loads(out)["changes"]], ["notes/old-name.md", "notes/new-name.md"])
        self.assertFalse((self.root / "notes/old-name.md").exists())
        self.assertEqual((self.root / "notes/new-name.md").read_bytes(), b"note\n")
        self.assertIn("R  notes/old-name.md -> notes/new-name.md", git(self.root, "status", "--porcelain"))
        code, out, _ = self.run_main(plan)
        self.assertEqual(json.loads(out), {"changes": []})  # already moved
        (self.root / "notes/old-name.md").write_bytes(b"note again\n")
        code, out, err = self.run_main(plan)
        self.assertEqual(code, 1)
        self.assertIn("both `notes/old-name.md` and `notes/new-name.md` exist", err)

    def test_a_change_after_a_rename_is_judged_against_the_moved_file(self):
        def plan(root):
            yield _migration.Rename("notes/old-name.md", "notes/new-name.md")
            yield _migration.Change("notes/new-name.md", "note\n")  # the content it already has
        code, out, _ = self.run_main(plan)
        self.assertEqual(len(json.loads(out)["changes"]), 2)
        self.assertEqual(_migration.resolve(self.root, plan(self.root))[-1][0], "rename")

    def test_a_path_outside_the_repository_is_refused(self):
        for bad in ("../outside.yaml", "/etc/passwd", "C:/x.yaml", ".git/config", "a//b.yaml"):
            with self.subTest(path=bad):
                code, _, err = self.run_main(lambda root: iter([_migration.Change(bad, "x\n")]))
                self.assertEqual(code, 1, err)
                self.assertIn("outside the repository", err)

    def test_a_file_that_is_not_utf8_is_refused(self):
        (self.root / "registry/a.yaml").write_bytes(b"rzeczy: [\xff]\n")
        git(self.root, "commit", "-q", "-am", "latin-1")
        code, _, err = self.run_main(self.rename_keys)
        self.assertEqual(code, 1)
        self.assertIn("registry/a.yaml: not UTF-8 text", err)


class MigrationsTest(unittest.TestCase):
    """The update running a release's migrations: the client installed release 1 and filled a register in its
    shape; release 2 changes the shape, ships the migration and a tool that reads only the new shape."""

    base = test_update.UpdateTest
    tearDown = base.tearDown
    make_repo, write, read, commit = base.make_repo, base.write, base.read, base.commit
    run_update, assert_line, assert_no_line = base.run_update, base.assert_line, base.assert_no_line

    def setUp(self):
        self.base.setUp(self)
        code, out = self.run_update("--apply")  # release 1, installed
        self.assertEqual(code, 0, out)
        self.commit(self.kb, "release 1 and my register", {"registry/things.yaml": OLD})

    def release(self, migration=MIGRATION, name=MIGRATION_PATH, extra=None):
        self.commit(self.tpl, "release 2", {
            "tools/lint/lint.py": "lint v3\n",
            "tools/template-update/migrations/_migration.py": HELPER,
            # Neither the helper nor these match `NNNN-<slug>.py`: run as migrations, they would fail the plan.
            "tools/template-update/migrations/test_things.py": "raise SystemExit('a test is not a migration')\n",
            "tools/template-update/migrations/1-short.py": "raise SystemExit('not a migration name')\n",
            "tools/things/check.py": CHECKER,
            name: migration, **(extra or {})})

    def check(self):
        return subprocess.run([sys.executable, str(self.kb / "tools/things/check.py"), str(self.kb)],
                              capture_output=True, text=True, encoding="utf-8")

    def test_an_old_client_repository_reaches_the_new_shape_and_a_second_run_changes_nothing(self):
        self.release()
        code, out = self.run_update()
        self.assertEqual(code, 0, out)
        line = self.assert_line(out, "MIGRATE", "registry/things.yaml")
        self.assertIn("0001-things-in-english.py (files of wydanie-2026-01-01 and older): `rzeczy` → `things`", line)
        self.assertEqual(len(lines_with(out, "MIGRATE")), 1)
        self.assertNotIn("CONFLICT", out)
        self.assertEqual(self.read("registry/things.yaml"), OLD)  # the plan writes nothing

        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("done    migration 0001-things-in-english.py: 1 file(s) rewritten", out)
        self.assertIn("and the files the migrations rewrote", out)
        self.assertEqual(self.read("registry/things.yaml"), NEW)  # every value and comment kept
        self.assertEqual(self.read("tools/lint/lint.py"), "lint v3\n")
        done = self.check()
        self.assertEqual(done.returncode, 0, done.stderr)  # the release's tool reads the migrated register

        git(self.kb, "add", "-A")
        git(self.kb, "commit", "-q", "-m", "release 2")
        code, out = self.run_update()
        self.assertEqual(code, 0, out)
        for action in (*update.WRITES, "MIGRATE", "SKIP", "CONFLICT"):
            self.assertFalse(lines_with(out, action), out)
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual(git(self.kb, "status", "--porcelain"), "")  # the second run changed nothing

    def test_a_register_checked_out_with_crlf_keeps_it(self):
        self.commit(self.kb, "crlf", {"registry/things.yaml": OLD.replace("\n", "\r\n").encode()})
        self.release()
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertEqual((self.kb / "registry/things.yaml").read_bytes(), NEW.replace("\n", "\r\n").encode())

    def test_a_migration_that_refuses_a_file_stops_the_apply_before_anything_is_written(self):
        self.commit(self.kb, "mixed", {"registry/things.yaml": OLD + "things: []\n"})
        self.release()
        code, out = self.run_update()
        self.assertEqual(code, 0, out)
        line = self.assert_line(out, "CONFLICT", MIGRATION_PATH)
        self.assertIn("refused (exit 1): registry/things.yaml: both `rzeczy` and `things`", line)
        self.assertIn("--apply writes nothing until that is fixed", out)
        code, out = self.run_update("--apply")
        self.assertEqual(code, 2, out)
        self.assertIn("a migration of your files cannot run", out)
        self.assertEqual(self.read("tools/lint/lint.py"), "lint v2\n")  # nothing of the release written either
        self.assertFalse((self.kb / "tools/things/check.py").exists())

    def test_a_file_with_uncommitted_changes_holds_its_migration_and_the_apply(self):
        self.release()
        self.write(self.kb, "registry/things.yaml", OLD + "  - name: desk\n")
        code, out = self.run_update("--apply")
        self.assertEqual(code, 2, out)
        self.assertIn("uncommitted changes", self.assert_line(out, "SKIP", "registry/things.yaml"))
        self.assertEqual(self.read("registry/things.yaml"), OLD + "  - name: desk\n")
        self.assertEqual(self.read("tools/lint/lint.py"), "lint v2\n")

    def test_a_migration_may_not_write_the_foundation_git_the_record_or_the_history(self):
        for bad, why in (("tools/lint/lint.py", "a file of the foundation"), ("events/2026/x.jsonl", "the history"),
                         ("sessions/x.md", "the history"), (update.STATE_PATH, "the update's own record"),
                         (".git/config", "git"), ("../outside.yaml", "outside the repository")):
            with self.subTest(path=bad):
                self.release(migration=printing(bad))
                code, out = self.run_update()
                self.assertEqual(code, 0, out)
                self.assertIn(why, self.assert_line(out, "CONFLICT", MIGRATION_PATH))
                self.assertFalse(lines_with(out, "MIGRATE"), out)

    def test_a_keep_file_the_client_fills_in_may_be_migrated(self):
        self.release(migration=printing("tools/tasks/schema.yaml"))
        code, out = self.run_update()
        self.assertEqual(code, 0, out)
        self.assert_line(out, "MIGRATE", "tools/tasks/schema.yaml")

    def test_a_migration_that_writes_in_a_dry_run_is_a_conflict(self):
        self.release(migration="import pathlib, sys\npathlib.Path(sys.argv[1], 'registry/things.yaml').write_text('x')\n"
                               + printing())
        code, out = self.run_update()
        self.assertEqual(code, 0, out)
        self.assertIn("although it ran without --write", self.assert_line(out, "CONFLICT", MIGRATION_PATH))

    def test_a_migration_that_prints_no_result_is_a_conflict(self):
        self.release(migration="print('done, 1 file')\n")
        code, out = self.run_update()
        self.assertIn("printed something other than its JSON result", self.assert_line(out, "CONFLICT", MIGRATION_PATH))

    def test_a_run_limited_with_only_leaves_the_migrations_to_the_whole_release(self):
        self.release()
        code, out = self.run_update("--only", "tools/things", "--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("Migrations of your files: not run — the run is limited with --only", out)
        self.assertEqual(self.read("registry/things.yaml"), OLD)
        self.assertTrue((self.kb / "tools/things/check.py").exists())

    def test_a_migration_that_leaves_work_for_the_next_run_is_reported(self):
        # Appends a line on every run: never done, so the second run after the write still finds work.
        growing = MIGRATION.replace(
            'if old:\n            yield Change(rel, ("\\n" + text).replace("\\nrzeczy:", "\\nthings:")[1:], "`rzeczy` → `things`", newline)',
            'yield Change(rel, text + "# again\\n", "grows", newline)')
        self.assertNotEqual(growing, MIGRATION)
        self.release(migration=growing)
        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("FAILED  migration 0001-things-in-english.py: a second run still finds 1 file(s)", out)
        self.assertEqual(self.read("tools/lint/lint.py"), "lint v3\n")  # the update itself stays

    def test_the_plan_names_the_migration_lines_and_the_counts(self):
        self.release()
        code, out = self.run_update()
        self.assertRegex(out, r"Plan: .*\b1 migrate\b")


class ShippedMigrationsTest(unittest.TestCase):
    """Every migration this release carries keeps the contract (migrations/README.md): its name, the release its
    files come from, and an empty result on a repository that holds none of the files it migrates."""

    def test_each_shipped_migration_keeps_the_contract(self):
        folder = HERE / "migrations"
        shipped = sorted(p for p in folder.glob("*.py") if update.MIGRATION_NAME.match(p.name))
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            empty = Path(tmp)
            git(empty, "init", "-q", "-b", "main")
            for script in shipped:
                with self.subTest(migration=script.name):
                    since = update.migration_from(script)
                    self.assertIsNotNone(since, "no FROM_RELEASE")
                    self.assertRegex(since, r"^wydanie-\d{4}-\d{2}-\d{2}(-[a-z0-9]+)?$")
                    self.assertTrue((folder / "tests").is_dir() and any((folder / "tests").glob(
                        f"test_{script.stem[:4]}*.py")), "no test beside it in migrations/tests/")
                    changes, problem = update.run_migration(folder.parents[2], empty, str(script.relative_to(
                        folder.parents[2])).replace("\\", "/"), write=False)
                    self.assertIsNone(problem)
                    self.assertEqual(changes, [])


if __name__ == "__main__":
    unittest.main()
