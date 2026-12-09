#!/usr/bin/env python3
"""Migrations that build on each other, and the plan's copy of the repository they run on.

A release carries every migration a client on an older release may need, so one file can pass through
several in turn: the first takes `rzeczy` to `items`, the next `items` to `things`. The plan runs them
on a copy of the repository, each one's result written there for the next to read, so the next one is
planned on the file it will meet — and the repository itself stays as it was. Beside it, a rename the
helper refuses because a folder stands at either end.

    tools/py -m unittest tools/template-update/test_migrations_in_turn.py
"""

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "migrations"))
import _migration  # noqa: E402
# The modules, not their classes: a test class imported here would run a second time.
import test_migrations  # noqa: E402
import test_update  # noqa: E402
from test_update import git, lines_with  # noqa: E402

MIGRATIONS = "tools/template-update/migrations"
FIRST, SECOND = f"{MIGRATIONS}/0001-items.py", f"{MIGRATIONS}/0002-things.py"
MIDDLE = test_migrations.OLD.replace("rzeczy:", "items:")


def renaming(old, new, since):
    """The register's key `old` becomes `new` — the shipped example migration with other words."""
    return (test_migrations.MIGRATION.replace("rzeczy", old).replace("things", new)
            .replace("wydanie-2026-01-01", since))


class InTurnTest(unittest.TestCase):
    """Release 2 carries both migrations; the client installed release 1 and filled the register."""

    mig = test_migrations.MigrationsTest
    base = test_update.UpdateTest
    setUp, tearDown = mig.setUp, mig.tearDown
    make_repo, write, read, commit = mig.make_repo, mig.write, mig.read, mig.commit
    run_update, assert_line = mig.run_update, mig.assert_line

    def release(self, first=None):
        self.commit(self.tpl, "release 2", {
            "tools/lint/lint.py": "lint v3\n",
            f"{MIGRATIONS}/_migration.py": test_migrations.HELPER,
            FIRST: first or renaming("rzeczy", "items", "wydanie-2026-01-01"),
            SECOND: renaming("items", "things", "wydanie-2026-02-01")})

    def test_the_second_migration_is_planned_on_what_the_first_leaves_and_both_run(self):
        self.release()
        code, out = self.run_update()
        self.assertEqual(code, 0, out)
        lines = lines_with(out, "MIGRATE")
        self.assertEqual(len(lines), 2, out)
        self.assertIn("0001-items.py (files of wydanie-2026-01-01 and older): `rzeczy` → `items`", lines[0])
        self.assertIn("0002-things.py (files of wydanie-2026-02-01 and older): `items` → `things`", lines[1])
        self.assertEqual(self.read("registry/things.yaml"), test_migrations.OLD)  # the plan writes nothing here
        self.assertEqual(git(self.kb, "status", "--porcelain"), "")

        code, out = self.run_update("--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("done    migration 0001-items.py: 1 file(s) rewritten", out)
        self.assertIn("done    migration 0002-things.py: 1 file(s) rewritten", out)
        self.assertNotIn("FAILED", out)
        self.assertNotIn("beyond the plan", out)
        self.assertEqual(self.read("registry/things.yaml"), test_migrations.NEW)  # the new shape, every value kept

        git(self.kb, "add", "-A")
        git(self.kb, "commit", "-q", "-m", "release 2")
        code, out = self.run_update()
        self.assertEqual(code, 0, out)
        for action in ("MIGRATE", "SKIP", "CONFLICT"):
            self.assertFalse(lines_with(out, action), out)

    def test_a_register_already_in_the_middle_shape_meets_only_the_second(self):
        self.commit(self.kb, "my register, as release 1.5 left it", {"registry/things.yaml": MIDDLE})
        self.release()
        code, out = self.run_update()
        self.assertEqual(code, 0, out)
        lines = lines_with(out, "MIGRATE")
        self.assertEqual(len(lines), 1, out)
        self.assertIn("0002-things.py", lines[0])

    def test_a_first_migration_that_cannot_run_keeps_the_next_from_running(self):
        self.commit(self.kb, "a mixed register", {"registry/things.yaml": test_migrations.OLD + "items: []\n"})
        self.release()
        code, out = self.run_update()
        self.assertEqual(code, 0, out)
        line = self.assert_line(out, "CONFLICT", FIRST)
        self.assertIn("both `rzeczy` and `items`", line)
        self.assertIn("the migrations after it run once it is fixed", line)
        for action in ("MIGRATE", "SKIP", "CONFLICT"):  # the ADD of the file itself names it too
            self.assertFalse([ln for ln in lines_with(out, action) if "0002-things.py" in ln], out)
        code, out = self.run_update("--apply")
        self.assertEqual(code, 2, out)
        self.assertEqual(self.read("tools/lint/lint.py"), "lint v2\n")

    def test_a_migration_writing_in_its_dry_run_writes_the_copy_not_this_repository(self):
        self.release(first="import pathlib, sys\npathlib.Path(sys.argv[1], 'registry/things.yaml').write_text('x')\n"
                           + test_migrations.printing())
        code, out = self.run_update()
        self.assertEqual(code, 0, out)
        self.assertIn("although it ran without --write", self.assert_line(out, "CONFLICT", FIRST))
        self.assertEqual(self.read("registry/things.yaml"), test_migrations.OLD)
        self.assertEqual(git(self.kb, "status", "--porcelain"), "")


class RenameOntoAFolderTest(unittest.TestCase):
    """A folder reads as no file, so without a check its place would look free to a rename."""

    helper = test_migrations.HelperTest
    setUp, tearDown, run_main = helper.setUp, helper.tearDown, helper.run_main

    def test_a_rename_onto_a_folder_is_refused_and_moves_nothing(self):
        (self.root / "notes/new-name.md").mkdir()

        def plan(root):
            yield _migration.Rename("notes/old-name.md", "notes/new-name.md", "English name")
        for args in ((), ("--write",)):
            with self.subTest(args=args):
                code, out, err = self.run_main(plan, *args)
                self.assertEqual(code, 1, out)
                self.assertIn("`notes/new-name.md`: a folder stands where the migration moves a file", err)
                self.assertTrue((self.root / "notes/old-name.md").is_file())
                self.assertEqual(list((self.root / "notes/new-name.md").iterdir()), [])

    def test_a_rename_of_a_folder_is_refused(self):
        def plan(root):
            yield _migration.Rename("notes", "docs")
        code, out, err = self.run_main(plan, "--write")
        self.assertEqual(code, 1, out)
        self.assertIn("`notes`: a folder stands where the migration moves a file", err)
        self.assertTrue((self.root / "notes/old-name.md").is_file())
        self.assertFalse((self.root / "docs").exists())


if __name__ == "__main__":
    unittest.main()
