"""Tests for tools/tasks/activity.py — the date column of the scope indexes, from git.

    tools/py -m unittest tools/tasks/test_activity.py

Each test builds a throwaway git repository with the template's neutral task contract: one department
with a project and a collection of clients, a file-shaped collection of prospects, and their indexes.
Commits carry fixed dates (GIT_COMMITTER_DATE), so what git says is known; nothing here touches the
real repository.
"""

from __future__ import annotations

import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import yaml

HERE = Path(__file__).resolve().parent
NEUTRAL_SCHEMA = HERE.parents[1] / "tools" / "_neutral" / "tools" / "tasks" / "schema.yaml"
sys.path.insert(0, str(HERE))
import activity  # noqa: E402
import regen  # noqa: E402
import regen_today  # noqa: E402

DEPT = "departments/ALFA"
BOX = "name: ALFA\nprefix: alfa\ncollections:\n  clients: {shape: folder}\n  prospects: {shape: file}\n"
DEPARTMENTS_INDEX = ("# Działy\n\n| Dział | Stan | Ostatnia aktywność | Czym jest |\n|---|---|---|---|\n"
                     "| [ALFA](ALFA/status.md) | Active | 2026-01-01 | dział \\| opis z kreską |\n")
PROJECTS_INDEX = ("# ALFA — projekty\n\n| Projekt | Stan | Ostatnia aktywność | Czym jest |\n|---|---|---|---|\n"
                  "| [ONE](projects/ONE/status.md) | Active | 2026-01-01 | pierwszy |\n"
                  "| [TWO](projects/TWO/status.md) | Active | 2026-01-01 | drugi |\n")
CLIENTS_INDEX = ("# Klienci\n\n| Client | Status | Last Activity |\n|---|---|---|\n"
                 "| [ACME](ACME/client.md) | Active | — |\n| bez odnośnika | Active | 2026-01-01 |\n")
PROSPECTS_INDEX = ("# Prospekci\n\n| Prospect | Stage | Last Activity |\n|---|---|---|\n"
                   "| [Beta](beta.md) | lead | 2026-01-01 |\n")
OTHER_TABLE = "\n| Klucz | Last Sync |\n|---|---|\n| [ONE](projects/ONE/status.md) | 2026-01-01 |\n"


class ActivityCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        schema = yaml.safe_load(NEUTRAL_SCHEMA.read_text(encoding="utf-8"))
        schema["entity_roots"] = []
        schema.pop("template_example_entity", None)
        self.schema = self.write("tools/tasks/schema.yaml", yaml.safe_dump(schema, allow_unicode=True))
        self.write("departments/_index.md", DEPARTMENTS_INDEX)
        self.write(f"{DEPT}/box.yaml", BOX)
        self.write(f"{DEPT}/status.md", "# ALFA\n")
        self.write(f"{DEPT}/_index.md", PROJECTS_INDEX + OTHER_TABLE)
        for project in ("ONE", "TWO"):
            self.write(f"{DEPT}/projects/{project}/status.md", f"# {project}\n")
        self.write(f"{DEPT}/clients/_index.md", CLIENTS_INDEX)
        self.write(f"{DEPT}/clients/ACME/client.md", "# ACME\n")
        self.write(f"{DEPT}/prospects/_index.md", PROSPECTS_INDEX)
        self.write(f"{DEPT}/prospects/beta.md", "# Beta\n")
        self.git("init", "-q", "-b", "master")
        self.commit("2026-03-01", ".")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def read(self, rel: str) -> str:
        return (self.root / rel).read_text(encoding="utf-8")

    def env(self, day: str | None = None) -> dict:
        env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        if day:
            env["GIT_COMMITTER_DATE"] = env["GIT_AUTHOR_DATE"] = f"{day}T12:00:00+02:00"
        return env

    def git(self, *args, day: str | None = None) -> str:
        done = subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True, encoding="utf-8",
                              env=self.env(day))
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def commit(self, day: str, *paths: str, message: str | None = None) -> None:
        self.git("add", "-A", "--", *paths)
        self.git("commit", "-q", "--no-verify", "-m", message or f"change {day}", day=day)

    def run_tool(self, *args) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = activity.main(["--root", str(self.root), "--schema", str(self.schema), *args])
        return code, out.getvalue(), err.getvalue()

    def cell(self, rel: str, name: str) -> str:
        line = next(ln for ln in self.read(rel).splitlines() if ln.startswith(f"| [{name}]"))
        return activity.cells(line)[2]


class CheckAndWrite(ActivityCase):
    def test_check_names_every_row_git_disagrees_with(self):
        self.write(f"{DEPT}/projects/ONE/notes.md", "x\n")
        self.commit("2026-04-02", f"{DEPT}/projects/ONE")
        code, out, _ = self.run_tool("check")
        self.assertEqual(code, 1)
        self.assertIn(f"{DEPT}/_index.md:5: {DEPT}/projects/ONE — 2026-01-01 w indeksie, 2026-04-02 z gita", out)
        self.assertIn(f"{DEPT}/clients/_index.md:5: {DEPT}/clients/ACME — — w indeksie, 2026-03-01 z gita", out)
        self.assertIn(f"{DEPT}/prospects/_index.md:5: {DEPT}/prospects/beta.md — 2026-01-01 w indeksie", out)
        self.assertNotIn("bez odnośnika", out)                     # a row with no link is no entity's

    def test_write_brings_every_row_to_git_and_check_is_then_clean(self):
        self.write(f"{DEPT}/projects/ONE/notes.md", "x\n")
        self.commit("2026-04-02", f"{DEPT}/projects/ONE")
        code, _, _ = self.run_tool("write")
        self.assertEqual(code, 0)
        self.assertEqual(self.cell(f"{DEPT}/_index.md", "ONE"), "2026-04-02")
        self.assertEqual(self.cell(f"{DEPT}/_index.md", "TWO"), "2026-03-01")
        self.assertEqual(self.cell("departments/_index.md", "ALFA"), "2026-03-01")   # the project is not ALFA's own
        self.assertIn("| dział \\| opis z kreską |", self.read("departments/_index.md"))  # other cells untouched
        self.assertIn("| [ONE](projects/ONE/status.md) | 2026-01-01 |", self.read(f"{DEPT}/_index.md"))  # Last Sync
        self.commit("2026-04-03", ".")
        self.assertEqual(self.run_tool("check")[0], 0)              # the recompute is no activity of its own

    def test_write_leaves_a_file_with_other_work_alone(self):
        self.write("departments/_index.md", DEPARTMENTS_INDEX + "\nCudza praca.\n")
        _, _, err = self.run_tool("write")
        self.assertIn("departments/_index.md: niezacommitowane zmiany innej pracy", err)
        self.assertEqual(self.cell("departments/_index.md", "ALFA"), "2026-01-01")
        self.assertEqual(self.cell(f"{DEPT}/_index.md", "ONE"), "2026-03-01")

    def test_dry_run_writes_nothing(self):
        before = self.read(f"{DEPT}/_index.md")
        _, out, _ = self.run_tool("write", "--dry-run")
        self.assertIn("2026-01-01 → 2026-03-01", out)
        self.assertEqual(self.read(f"{DEPT}/_index.md"), before)


class OwnActivity(ActivityCase):
    def test_the_department_s_own_index_is_not_its_activity(self):
        regen.configure(self.root, self.schema)
        self.write(f"{DEPT}/_index.md", PROJECTS_INDEX.replace("pierwszy", "pierwszy projekt"))
        self.commit("2026-05-05", f"{DEPT}/_index.md")
        self.assertEqual(regen_today.own_activity(self.root / DEPT).isoformat(), "2026-03-01")
        self.write(f"{DEPT}/status.md", "# ALFA zmieniona\n")
        self.commit("2026-05-06", f"{DEPT}/status.md")
        self.assertEqual(regen_today.own_activity(self.root / DEPT).isoformat(), "2026-05-06")
        excluded = {regen.rel(p) for p in regen_today.own_activity_exclusions(self.root / DEPT)}
        self.assertEqual(excluded, {f"{DEPT}/projects", f"{DEPT}/clients", f"{DEPT}/prospects", f"{DEPT}/_index.md"})


class CompanyActivity(ActivityCase):
    """The company's projects are listed by `company/_index.md`, the way a department's are by its own."""

    def setUp(self):
        super().setUp()
        schema = yaml.safe_load(self.read("tools/tasks/schema.yaml"))
        schema["company"] = "company"
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(schema, allow_unicode=True))
        self.write("company/status.md", "# Company\n")
        self.write("company/_index.md", PROJECTS_INDEX.replace("ALFA", "Company"))
        for project in ("ONE", "TWO"):
            self.write(f"company/projects/{project}/status.md", f"# {project}\n")
        self.commit("2026-03-10", "company")

    def test_write_brings_the_row_of_a_company_project_to_git(self):
        self.write("company/projects/ONE/notes.md", "x\n")
        self.commit("2026-04-02", "company/projects/ONE")
        code, _, _ = self.run_tool("write")
        self.assertEqual(code, 0)
        self.assertEqual(self.cell("company/_index.md", "ONE"), "2026-04-02")
        self.assertEqual(self.cell("company/_index.md", "TWO"), "2026-03-10")
        self.commit("2026-04-03", ".")
        self.assertEqual(self.run_tool("check")[0], 0)

    def test_the_company_s_own_index_is_not_its_activity(self):
        regen.configure(self.root, self.schema)
        self.write("company/_index.md", PROJECTS_INDEX.replace("ALFA", "Company").replace("pierwszy", "pierwszy projekt"))
        self.commit("2026-05-05", "company/_index.md")
        self.assertEqual(regen_today.own_activity(self.root / "company").isoformat(), "2026-03-10")
        excluded = {regen.rel(p) for p in regen_today.own_activity_exclusions(self.root / "company")}
        self.assertEqual(excluded, {"company/projects", "company/_index.md"})


class Stage(ActivityCase):
    def stage(self, day: str) -> tuple[int, str, str]:
        return self.run_tool("stage", "--date", day)

    def test_the_rows_of_touched_entities_get_the_commit_s_date_in_what_the_commit_holds(self):
        self.write(f"{DEPT}/projects/ONE/notes.md", "x\n")
        self.write(f"{DEPT}/prospects/beta.md", "# Beta\nzmiana\n")
        self.git("add", f"{DEPT}/projects/ONE/notes.md", f"{DEPT}/prospects/beta.md")
        code, out, err = self.stage("2026-06-01")
        self.assertEqual(code, 0, err)
        self.assertEqual(sorted(out.split()), [f"{DEPT}/_index.md", f"{DEPT}/prospects/_index.md"])
        staged = self.git("show", f":{DEPT}/_index.md")
        self.assertIn("| [ONE](projects/ONE/status.md) | Active | 2026-06-01 |", staged)
        self.assertIn("| [TWO](projects/TWO/status.md) | Active | 2026-01-01 |", staged)   # untouched: as it was
        self.assertIn("| [Beta](beta.md) | lead | 2026-06-01 |", self.git("show", f":{DEPT}/prospects/_index.md"))
        self.assertNotIn("2026-06-01", self.git("show", ":departments/_index.md"))         # ALFA's own: untouched
        self.assertEqual(self.cell(f"{DEPT}/_index.md", "ONE"), "2026-06-01")              # the working tree too

    def test_other_work_in_the_index_file_stays_out_of_the_commit(self):
        self.write(f"{DEPT}/status.md", "# ALFA zmieniona\n")
        self.git("add", f"{DEPT}/status.md")
        self.write("departments/_index.md", DEPARTMENTS_INDEX + "\nCudza praca.\n")      # unstaged, somebody's
        self.stage("2026-06-02")
        staged = self.git("show", ":departments/_index.md")
        self.assertIn("| [ALFA](ALFA/status.md) | Active | 2026-06-02 |", staged)
        self.assertNotIn("Cudza praca", staged)
        working = self.read("departments/_index.md")
        self.assertIn("Cudza praca", working)
        self.assertIn("2026-06-02", working)

    def test_a_commit_of_the_index_alone_or_of_no_entity_stages_nothing(self):
        self.write(f"{DEPT}/_index.md", PROJECTS_INDEX + "\nDopisek.\n")
        self.write("README.md", "x\n")
        self.git("add", f"{DEPT}/_index.md", "README.md")
        code, out, _ = self.stage("2026-06-03")
        self.assertEqual((code, out), (0, ""))
        self.assertNotIn("2026-06-03", self.git("show", ":departments/_index.md"))

    def test_a_row_already_at_the_date_is_left_as_it_is(self):
        self.write(f"{DEPT}/projects/TWO/notes.md", "x\n")
        self.git("add", f"{DEPT}/projects/TWO/notes.md")
        self.assertEqual(self.stage("2026-01-01")[1], "")

    def test_after_the_commit_the_column_is_what_git_says(self):
        self.write(f"{DEPT}/clients/ACME/notes.md", "x\n")
        self.git("add", f"{DEPT}/clients/ACME/notes.md")
        self.stage("2026-07-07")
        self.git("commit", "-q", "--no-verify", "-m", "acme", day="2026-07-07")
        self.git("checkout", "-q", "--", ".")
        self.assertEqual(self.cell(f"{DEPT}/clients/_index.md", "ACME"), "2026-07-07")
        code, out, _ = self.run_tool("check")
        self.assertNotIn("ACME", out)


ONE = f"{DEPT}/projects/ONE"


class MoveCase(ActivityCase):
    """The stamp and the contract's rule of a move (`activity`): what `stage` leaves alone, and what
    `check` and `write` then find. The variable of the foundation's own commits is set or removed by
    each test, never inherited from the run."""

    def set_activity(self, value: dict) -> None:
        schema = yaml.safe_load(self.read("tools/tasks/schema.yaml"))
        schema["activity"] = value
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(schema, allow_unicode=True))
        self.commit("2026-03-01", "tools/tasks/schema.yaml", message="chore(sys): the contract's rule of a move")

    def stage(self, day: str, close_pass: bool = False) -> tuple[int, str, str]:
        with mock.patch.dict(os.environ):
            os.environ.pop("CLOSE_PASS_ACTIVE", None)
            if close_pass:
                os.environ["CLOSE_PASS_ACTIVE"] = "1"
            return self.run_tool("stage", "--date", day)

    def staged_cell(self, name: str) -> str:
        line = next(ln for ln in self.git("show", f":{DEPT}/_index.md").splitlines() if ln.startswith(f"| [{name}]"))
        return activity.cells(line)[2]

    def start_merge(self) -> None:
        """A merge stopped before its commit (MERGE_HEAD): each side changed ONE."""
        self.git("checkout", "-q", "-b", "side")
        self.write(f"{ONE}/side.md", "side\n")
        self.commit("2026-04-01", ONE, message="feat(ONE): side work")
        self.git("checkout", "-q", "master")
        self.write(f"{ONE}/main.md", "main\n")
        self.commit("2026-04-02", ONE, message="feat(ONE): main work")
        self.git("merge", "-q", "--no-commit", "--no-ff", "side", day="2026-06-01")
        self.git("rev-parse", "-q", "--verify", "MERGE_HEAD")

    def staged_change(self) -> None:
        self.write(f"{ONE}/notes.md", "x\n")
        self.git("add", f"{ONE}/notes.md")


class StageWithTheKey(MoveCase):
    def setUp(self):
        super().setUp()
        self.set_activity({"skip_merges": True, "housekeeping_scopes": ["sys"]})

    def test_a_merge_ending_in_a_commit_leaves_the_column_as_it_is(self):
        self.start_merge()
        self.assertEqual(self.stage("2026-06-01")[:2], (0, ""))
        self.assertEqual(self.staged_cell("ONE"), "2026-01-01")
        self.assertEqual(self.cell(f"{DEPT}/_index.md", "ONE"), "2026-01-01")
        self.git("commit", "-q", "--no-verify", "--no-edit", day="2026-06-01")
        self.assertEqual(activity.git_date(self.root / ONE), "2026-04-02")   # the merge is no move

    def test_a_merge_is_stamped_when_merges_are_moves(self):
        self.set_activity({"housekeeping_scopes": ["sys"]})
        self.start_merge()
        self.assertEqual(self.stage("2026-06-01")[1].split(), [f"{DEPT}/_index.md"])
        self.assertEqual(self.staged_cell("ONE"), "2026-06-01")

    def test_a_commit_of_the_foundation_s_tools_leaves_the_column_as_it_is(self):
        self.staged_change()
        self.assertEqual(self.stage("2026-06-01", close_pass=True)[:2], (0, ""))
        self.assertEqual(self.staged_cell("ONE"), "2026-01-01")
        self.assertEqual(self.cell(f"{DEPT}/_index.md", "ONE"), "2026-01-01")

    def test_a_housekeeping_commit_that_moved_the_date_is_named_and_written_back(self):
        self.staged_change()
        self.stage("2026-06-01")                      # the stamp presumes a move
        self.git("commit", "-q", "--no-verify", "-m", "chore(sys): porządek w notatkach", day="2026-06-01")
        code, out, _ = self.run_tool("check")
        self.assertEqual(code, 1)
        self.assertIn(f"{DEPT}/_index.md:5: {ONE} — 2026-06-01 w indeksie, 2026-03-01 z gita", out)
        self.run_tool("write")
        self.assertEqual(self.cell(f"{DEPT}/_index.md", "ONE"), "2026-03-01")
        self.assertEqual(self.run_tool("check")[0], 0)

    def test_a_close_pass_commit_without_a_housekeeping_scope_is_named_and_written(self):
        self.staged_change()
        self.stage("2026-06-02", close_pass=True)
        self.git("commit", "-q", "--no-verify", "-m", "docs(ONE): przebieg zamknięcia", day="2026-06-02")
        code, out, _ = self.run_tool("check")
        self.assertEqual(code, 1)
        self.assertIn(f"{DEPT}/_index.md:5: {ONE} — 2026-01-01 w indeksie, 2026-06-02 z gita", out)
        self.run_tool("write")
        self.assertEqual(self.cell(f"{DEPT}/_index.md", "ONE"), "2026-06-02")

    def test_a_commit_that_skipped_the_hook_is_named_and_written(self):
        self.write(f"{ONE}/notes.md", "x\n")
        self.commit("2026-06-03", ONE, message="feat(ONE): oferta wysłana")
        code, out, _ = self.run_tool("check")
        self.assertEqual(code, 1)
        self.assertIn(f"{DEPT}/_index.md:5: {ONE} — 2026-01-01 w indeksie, 2026-06-03 z gita", out)
        self.run_tool("write")
        self.assertEqual(self.cell(f"{DEPT}/_index.md", "ONE"), "2026-06-03")


class StageWithoutTheKey(MoveCase):
    """No `activity` key: a merge and a commit of the foundation's own tools are stamped as before."""

    def test_a_merge_ending_in_a_commit_is_stamped(self):
        self.start_merge()
        self.assertEqual(self.stage("2026-06-01")[1].split(), [f"{DEPT}/_index.md"])
        self.assertEqual(self.staged_cell("ONE"), "2026-06-01")

    def test_a_commit_of_the_foundation_s_tools_is_stamped(self):
        self.staged_change()
        self.assertEqual(self.stage("2026-06-01", close_pass=True)[1].split(), [f"{DEPT}/_index.md"])
        self.assertEqual(self.staged_cell("ONE"), "2026-06-01")


class Cells(unittest.TestCase):
    def test_an_escaped_pipe_is_part_of_its_cell(self):
        line = "| a | b \\| c | d |"
        self.assertEqual(activity.cells(line), ["a", "b \\| c", "d"])
        self.assertEqual(activity.with_cell(line, 2, "x"), "| a | b \\| c | x |")


class FieldValidatorTest(ActivityCase):
    """The dates of last activity are git's, not a task header's: a field validator of the
    contract that fails on import is no business of this tool — it reads the contract and runs
    none of the instance's code."""

    def test_a_validator_that_fails_on_import_is_no_contract_error_here(self):
        schema = yaml.safe_load(self.read("tools/tasks/schema.yaml"))
        schema["field_validators"] = {"remind": {"module": "tools/acme/remind.py",
                                                 "function": "remind_errors", "settings": "reminders"}}
        schema["reminders"] = {"lead_days": 3}
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(schema, allow_unicode=True))
        self.write("tools/acme/remind.py", "raise RuntimeError('half-edited')\n")
        self.commit("2026-03-02", ".")
        code, out, err = self.run_tool("check")
        self.assertIn(code, (0, 1), err)
        self.assertNotIn("contract", err)
        self.assertNotIn("remind", out + err)


if __name__ == "__main__":
    unittest.main()
