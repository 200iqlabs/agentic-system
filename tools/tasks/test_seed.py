"""Tests for seed.py — run with `tools/py -m unittest tools/tasks/test_seed.py`.

Each test builds a throwaway repository: the neutral task contract with a company and one
department, a registry index and the boards, and the templates the case needs. The tool is called
in-process through main(), so the exit code a caller would see is checked too. The tests that
need git (a station file, an origin with higher numbers) make a real repository in the temporary
folder — the origin is a bare repository beside it, so nothing leaves the machine.
"""

import io
import os
import random
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import yaml

HERE = Path(__file__).resolve().parent
# The neutral task contract the tests were written for: the contract beside this file is this
# repository's own, which the tools read by default.
NEUTRAL_SCHEMA = HERE.parents[1] / "tools" / "_neutral" / "tools" / "tasks" / "schema.yaml"
SHIPPED_COMPANY_TEMPLATES = HERE / "seed" / "company"
sys.path.insert(0, str(HERE))
import id_alloc  # noqa: E402
import seed  # noqa: E402
import task_header  # noqa: E402

TODAY = "2026-10-26"
STATUS = ("# Status\n\n| Stan | Pozycja | Piłka | Notatka |\n|---|---|---|---|\n\n"
          "## Tasks\n\n<!-- AUTO:START -->\n<!-- AUTO:END -->\n")
COMPANY_TEMPLATES = "tools/tasks/seed/company"
DEPARTMENT = "departments/ALPHA"


def template(title='"A seed task"', **fields) -> str:
    """A template; a field given as None is left out. Values are written as text, as a person would type them."""
    values = {"title": title, "owner": "alice", **fields}
    header = "".join(f"{k}: {v}\n" for k, v in values.items() if v is not None)
    return f"---\n{header}---\n\n## Why\n\nBecause.\n"


def task(task_id, title='"Existing"', **fields) -> str:
    values = {"id": task_id, "title": title, "owner": "alice", "status": "open",
              "priority": "normal", "created": "2026-09-01", **fields}
    header = "".join(f"{k}: {v}\n" for k, v in values.items())
    return f"---\n{header}---\n\nBody.\n"


def with_crlf(path: Path) -> bytes:
    """Give a file Windows line endings in place — as a checkout under `core.autocrlf=true` does —
    and return its bytes. The file is written as bytes: `write_text` would translate the endings
    by the platform, and the case under test is the endings on disk, not the platform's."""
    data = path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    path.write_bytes(data)
    return data


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.com",
                    *args], check=True, capture_output=True)


def header_of(path: Path) -> dict:
    """The header as the registry reads it — dates stay text."""
    return task_header.read(path.read_text(encoding="utf-8"))


class SeedFixture(unittest.TestCase):
    def setUp(self):
        # A station or a cloud session may name a person for real; every case starts without one.
        patcher = mock.patch.dict(os.environ, {"TASK_RESERVE_REMOTE": "origin", "TASK_RESERVE_BRANCH": "main"})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("STATION_PERSON", None)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve() / "repo"
        self.root.mkdir()
        schema = yaml.safe_load(NEUTRAL_SCHEMA.read_text(encoding="utf-8"))
        schema["entity_roots"] = []
        schema["departments"] = {"roots": ["departments"], "marker": "box.yaml", "projects_dir": "projects"}
        schema["company"] = "company"
        schema["id_prefix"] = "TST"
        schema.pop("template_example_entity", None)
        self.schema_path = self.write("tools/tasks/schema.yaml", yaml.safe_dump(schema, allow_unicode=True))
        self.write("context/tasks/_index.md", "# Tasks\n\n<!-- AUTO:START -->\n<!-- AUTO:END -->\n")
        self.write("company/status.md", STATUS)
        self.write(f"{DEPARTMENT}/box.yaml", "name: ALPHA\n")
        self.write(f"{DEPARTMENT}/status.md", STATUS)
        self.write(f"{DEPARTMENT}/projects/BETA/status.md", STATUS)

    def write(self, rel, text) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def run_seed(self, command, *extra, no_fetch=True) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        argv = [command, "--root", str(self.root), "--schema", str(self.schema_path), *extra]
        if command != "check":
            argv += ["--today", TODAY]
            if no_fetch:
                argv.append("--no-fetch")
        with redirect_stdout(out), redirect_stderr(err):
            code = seed.main(argv)
        return code, out.getvalue(), err.getvalue()

    def tasks(self, entity="company") -> list[Path]:
        folder = self.root / entity / "tasks"
        return sorted(folder.glob("*.md")) if folder.is_dir() else []

    def company_templates(self, **named):
        """Write templates into the company's folder: slug → template text."""
        for slug, text in named.items():
            self.write(f"{COMPANY_TEMPLATES}/{slug}.md", text)

    def init_git(self):
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.root)], check=True, capture_output=True)


class PlanTest(SeedFixture):
    def test_plan_names_number_path_title_and_start_and_writes_nothing(self):
        self.company_templates(first=template('"Set it up"', start_in_days=0, priority="high"))
        code, out, err = self.run_seed("plan", "--home", "company")
        self.assertEqual(code, 0, err)
        self.assertIn("WOULD-CREATE company/tasks/first.md TST-1", out)
        self.assertIn('"Set it up"', out)
        self.assertIn("priority high", out)
        self.assertIn(f"start {TODAY}", out)
        self.assertIn("plan: 1 to create, 0 already made, 0 refused", out)
        self.assertEqual(self.tasks(), [])
        self.assertNotIn("TST-1", (self.root / "context/tasks/_index.md").read_text(encoding="utf-8"))

    def test_nothing_waiting_is_a_plain_plan(self):
        code, out, _ = self.run_seed("plan")
        self.assertEqual(code, 0)
        self.assertIn("plan: 0 to create", out)

    def test_numbers_continue_the_series_archives_included(self):
        self.write(f"{DEPARTMENT}/projects/BETA/tasks/live.md", task("TST-5"))
        self.write(f"{DEPARTMENT}/tasks/_archive/old.md", task("TST-9", status="done", closed="2026-09-02"))
        self.company_templates(first=template(start_in_days=0))
        _, out, _ = self.run_seed("plan", "--home", "company")
        self.assertIn("company/tasks/first.md TST-10", out)

    def planned(self, *extra) -> list[tuple[str, str]]:
        """(template slug, number) of every task of a plan, in the order they would be made."""
        _, out, _ = self.run_seed("plan", *extra)
        return [(Path(line.split()[1]).stem, line.split()[2])
                for line in out.splitlines() if line.startswith("WOULD-CREATE")]

    def test_numbers_follow_the_start_then_a_missing_start_then_the_pool(self):
        self.company_templates(
            a_pool=template('"Pool"'),
            b_late=template('"Late"', start_in_days=30),
            c_soon=template('"Soon"', start_in_days=1),
            d_due_only=template('"Due only"', due_in_days=5),
        )
        self.assertEqual(self.planned("--home", "company"), [
            ("c_soon", "TST-1"), ("b_late", "TST-2"), ("d_due_only", "TST-3"), ("a_pool", "TST-4")])

    def test_equal_starts_are_ordered_by_the_due_date_then_by_the_name(self):
        # Alphabetical order would be a, b, c, d, e; the order that is asked for is by start,
        # then by due (a missing due last), then by name.
        self.company_templates(
            a_no_due=template('"A"', start_in_days=0),
            b_due_14=template('"B"', start_in_days=0, due_in_days=14),
            c_due_3=template('"C"', start_in_days=0, due_in_days=3),
            d_no_due=template('"D"', start_in_days=0),
            e_due_3=template('"E"', start_in_days=0, due_in_days=3),
            f_start_2=template('"F"', start_in_days=2, due_in_days=2),
        )
        self.assertEqual([slug for slug, _ in self.planned("--home", "company")],
                         ["c_due_3", "e_due_3", "b_due_14", "a_no_due", "d_no_due", "f_start_2"])

    def test_templates_without_a_start_are_ordered_by_the_due_date_then_by_the_name(self):
        self.company_templates(
            a_pool=template('"A"'),
            b_due_9=template('"B"', due_in_days=9),
            c_due_2=template('"C"', due_in_days=2),
            d_pool=template('"D"'),
        )
        self.assertEqual([slug for slug, _ in self.planned("--home", "company")],
                         ["c_due_2", "b_due_9", "a_pool", "d_pool"])

    def test_the_order_holds_when_the_tasks_are_made(self):
        self.company_templates(
            a_later=template('"A"', start_in_days=3),
            b_first=template('"B"', start_in_days=0, due_in_days=1),
            c_second=template('"C"', start_in_days=0),
        )
        self.run_seed("apply", "--home", "company")
        made = {slug: header_of(self.root / f"company/tasks/{slug}.md")["id"]
                for slug in ("a_later", "b_first", "c_second")}
        self.assertEqual(made, {"b_first": "TST-1", "c_second": "TST-2", "a_later": "TST-3"})

    def test_readme_and_underscored_files_are_not_templates(self):
        self.company_templates(real=template())
        self.write(f"{COMPANY_TEMPLATES}/README.md", "# About these templates\n")
        self.write(f"{COMPANY_TEMPLATES}/_draft.md", "no header at all\n")
        code, out, err = self.run_seed("plan", "--home", "company")
        self.assertEqual(code, 0, err)
        self.assertIn("1 to create", out)

    def test_unknown_home_is_an_error(self):
        code, _, err = self.run_seed("plan", "--home", "NOWHERE")
        self.assertEqual(code, 2)
        self.assertIn("NOWHERE", err)


class ApplyTest(SeedFixture):
    def test_apply_writes_tasks_with_consecutive_numbers_and_recomputes_the_registry(self):
        self.write(f"{DEPARTMENT}/projects/BETA/tasks/live.md", task("TST-4"))
        self.company_templates(
            first=template('"First"', start_in_days=0, priority="high", group="onboarding"),
            second=template('"Second"', start_in_days=3, due_in_days=10),
        )
        code, out, err = self.run_seed("apply", "--home", "company")
        self.assertEqual(code, 0, err)
        self.assertIn("CREATED company/tasks/first.md TST-5", out)
        self.assertIn("CREATED company/tasks/second.md TST-6", out)
        self.assertIn("apply: 2 created, 0 already made, 0 refused", out)
        first = header_of(self.root / "company/tasks/first.md")
        self.assertEqual(first, {
            "id": "TST-5", "title": "First", "owner": "alice", "status": "todo", "priority": "high",
            "created": TODAY, "start": TODAY, "group": "onboarding",
            "source": f"seed:{COMPANY_TEMPLATES}/first.md"})
        second = header_of(self.root / "company/tasks/second.md")
        self.assertEqual((second["start"], second["due"], second["priority"]), ("2026-10-29", "2026-11-05", "normal"))
        self.assertIn("## Why", (self.root / "company/tasks/first.md").read_text(encoding="utf-8"))
        index = (self.root / "context/tasks/_index.md").read_text(encoding="utf-8")
        self.assertIn("`TST-5`", index)
        self.assertIn("`TST-6`", index)
        self.assertIn("REGENERATED", out)

    def test_a_second_apply_creates_nothing(self):
        self.company_templates(first=template(start_in_days=0))
        self.assertEqual(self.run_seed("apply", "--home", "company")[0], 0)
        before = (self.root / "company/tasks/first.md").read_text(encoding="utf-8")
        code, out, err = self.run_seed("apply", "--home", "company")
        self.assertEqual(code, 0, err)
        self.assertIn("apply: 0 created, 1 already made", out)
        self.assertIn("SKIP tools/tasks/seed/company/first.md", out)
        self.assertEqual((self.root / "company/tasks/first.md").read_text(encoding="utf-8"), before)
        self.assertEqual(len(self.tasks()), 1)

    def test_an_archived_task_counts_as_made(self):
        self.company_templates(first=template(start_in_days=0))
        self.run_seed("apply", "--home", "company")
        made = self.root / "company/tasks/first.md"
        archive = self.root / "company/tasks/_archive"
        archive.mkdir()
        made.rename(archive / "first.md")
        code, out, _ = self.run_seed("apply", "--home", "company")
        self.assertEqual(code, 0)
        self.assertIn("apply: 0 created, 1 already made", out)
        self.assertEqual(self.tasks(), [])
        self.assertEqual(self.run_seed("check", "--home", "company")[0], 0)

    def test_a_made_task_stored_with_crlf_still_counts_as_made(self):
        self.company_templates(first=template(start_in_days=0))
        self.assertEqual(self.run_seed("apply", "--home", "company")[0], 0)
        stored = with_crlf(self.root / "company/tasks/first.md")
        self.assertIn(b"\r\n", stored)
        code, out, err = self.run_seed("apply", "--home", "company")
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "")
        self.assertIn("apply: 0 created, 1 already made", out)
        self.assertIn("SKIP tools/tasks/seed/company/first.md", out)
        # Nothing is overwritten and the endings are not rewritten to make the comparison pass.
        self.assertEqual((self.root / "company/tasks/first.md").read_bytes(), stored)
        self.assertEqual(len(self.tasks()), 1)

    def test_a_made_task_stored_with_crlf_under_another_file_name_is_not_made_again(self):
        self.company_templates(first=template(start_in_days=0))
        self.run_seed("apply", "--home", "company")
        renamed = self.root / "company/tasks/renamed.md"
        (self.root / "company/tasks/first.md").rename(renamed)
        stored = with_crlf(renamed)
        code, out, err = self.run_seed("apply", "--home", "company")
        self.assertEqual(code, 0, err)
        self.assertIn("apply: 0 created, 1 already made", out)
        self.assertEqual([p.name for p in self.tasks()], ["renamed.md"])
        self.assertEqual(renamed.read_bytes(), stored)

    def test_an_archived_task_stored_with_crlf_counts_as_made(self):
        self.company_templates(first=template(start_in_days=0))
        self.run_seed("apply", "--home", "company")
        archive = self.root / "company/tasks/_archive"
        archive.mkdir()
        (self.root / "company/tasks/first.md").rename(archive / "first.md")
        with_crlf(archive / "first.md")
        code, out, err = self.run_seed("apply", "--home", "company")
        self.assertEqual(code, 0, err)
        self.assertIn("apply: 0 created, 1 already made", out)
        self.assertEqual(self.tasks(), [])

    def test_the_source_mark_is_read_however_it_is_written_when_the_endings_are_crlf(self):
        self.company_templates(first=template(start_in_days=0))
        marker = f"seed:{COMPANY_TEMPLATES}/first.md"
        for written in (f'"{marker}"', f"'{marker}'", marker, f'"{marker}"  ', f"{marker}\t"):
            with self.subTest(source=written):
                self.write("company/tasks/first.md", task("TST-7", source=written))
                with_crlf(self.root / "company/tasks/first.md")
                code, out, err = self.run_seed("apply", "--home", "company")
                self.assertEqual(code, 0, err)
                self.assertIn("apply: 0 created, 1 already made", out)

    def test_a_template_stored_with_crlf_makes_the_same_task_as_one_with_lf(self):
        self.company_templates(first=template('"Set it up"', start_in_days=0, priority="high"))
        with_crlf(self.root / COMPANY_TEMPLATES / "first.md")
        code, out, err = self.run_seed("apply", "--home", "company")
        self.assertEqual(code, 0, err)
        self.assertIn("CREATED company/tasks/first.md TST-1", out)
        made = (self.root / "company/tasks/first.md").read_bytes()
        self.assertNotIn(b"\r", made)
        self.assertTrue(made.endswith(b"## Why\n\nBecause.\n"))
        header = header_of(self.root / "company/tasks/first.md")
        self.assertEqual((header["title"], header["priority"]), ("Set it up", "high"))
        self.assertEqual(self.run_seed("check", "--home", "company")[0], 0)

    def test_a_new_template_is_made_beside_one_made_before(self):
        self.company_templates(first=template(start_in_days=0))
        self.run_seed("apply", "--home", "company")
        self.company_templates(second=template('"Second"', start_in_days=2))
        code, out, _ = self.run_seed("apply", "--home", "company")
        self.assertEqual(code, 0)
        self.assertIn("CREATED company/tasks/second.md TST-2", out)
        self.assertIn("apply: 1 created, 1 already made", out)

    def test_a_task_under_the_name_from_another_source_refuses_that_template_only(self):
        self.write("company/tasks/clash.md", task("TST-3", '"Mine"'))
        self.company_templates(clash=template('"Clashing"', start_in_days=0),
                               fine=template('"Fine"', start_in_days=1))
        code, out, err = self.run_seed("apply", "--home", "company")
        self.assertEqual(code, 2)
        self.assertIn("ERROR tools/tasks/seed/company/clash.md: refused", err)
        self.assertIn("company/tasks/clash.md already exists", err)
        self.assertIn("CREATED company/tasks/fine.md TST-4", out)
        self.assertEqual(header_of(self.root / "company/tasks/clash.md")["title"], "Mine")

    def test_the_header_the_registry_reads_is_valid(self):
        self.company_templates(first=template('"Quote \\" and colon: here"', start_in_days=0))
        self.assertEqual(self.run_seed("apply", "--home", "company")[0], 0)
        self.assertEqual(header_of(self.root / "company/tasks/first.md")["title"], 'Quote " and colon: here')

    def test_a_department_gets_its_own_tasks_from_its_folder(self):
        self.write(f"{DEPARTMENT}/seed-tasks/intro.md", template('"Department start"', start_in_days=2))
        code, out, err = self.run_seed("apply", "--home", DEPARTMENT)
        self.assertEqual(code, 0, err)
        self.assertIn(f"CREATED {DEPARTMENT}/tasks/intro.md TST-1", out)
        self.assertEqual(header_of(self.root / DEPARTMENT / "tasks/intro.md")["source"],
                         f"seed:{DEPARTMENT}/seed-tasks/intro.md")
        index = (self.root / "context/tasks/_index.md").read_text(encoding="utf-8")
        self.assertIn("`TST-1`", index)

    def test_all_covers_the_company_and_every_department_with_a_folder(self):
        self.company_templates(first=template(start_in_days=0))
        self.write(f"{DEPARTMENT}/seed-tasks/intro.md", template('"Department start"', start_in_days=2))
        code, out, err = self.run_seed("apply")
        self.assertEqual(code, 0, err)
        self.assertIn("company/tasks/first.md", out)
        self.assertIn(f"{DEPARTMENT}/tasks/intro.md", out)
        self.assertIn("apply: 2 created", out)

    def test_home_for_a_non_department_needs_templates(self):
        code, _, err = self.run_seed("plan", "--home", f"{DEPARTMENT}/projects/BETA")
        self.assertEqual(code, 2)
        self.assertIn("not a department", err)


class OwnerTest(SeedFixture):
    def test_person_without_a_station_person_is_refused_and_the_literal_owner_goes_on(self):
        self.init_git()
        self.company_templates(mine=template('"Mine"', owner="person", start_in_days=0),
                               fixed=template('"Fixed"', owner="bob", start_in_days=1))
        code, out, err = self.run_seed("apply", "--home", "company")
        self.assertEqual(code, 2)
        self.assertIn("mine.md: refused", err)
        self.assertIn("CLAUDE.local.md", err)
        self.assertFalse((self.root / "company/tasks/mine.md").exists())
        self.assertEqual(header_of(self.root / "company/tasks/fixed.md")["owner"], "bob")
        self.assertIn("CREATED company/tasks/fixed.md TST-1", out)

    def test_person_outside_git_and_without_the_variable_is_refused(self):
        self.company_templates(mine=template(owner="person", start_in_days=0))
        code, _, err = self.run_seed("plan", "--home", "company")
        self.assertEqual(code, 2)
        self.assertIn("names no person", err)

    def test_person_is_read_from_the_station_file(self):
        self.init_git()
        self.write("CLAUDE.local.md", "# Notes\n\nperson: bob\n")
        self.company_templates(mine=template(owner="person", start_in_days=0))
        code, out, err = self.run_seed("apply", "--home", "company")
        self.assertEqual(code, 0, err)
        self.assertEqual(header_of(self.root / "company/tasks/mine.md")["owner"], "bob")

    def test_person_is_read_from_the_variable(self):
        self.company_templates(mine=template(owner="person", start_in_days=0))
        with mock.patch.dict(os.environ, {"STATION_PERSON": "alice"}):
            code, _, err = self.run_seed("apply", "--home", "company")
        self.assertEqual(code, 0, err)
        self.assertEqual(header_of(self.root / "company/tasks/mine.md")["owner"], "alice")

    def test_a_person_the_contract_does_not_know_is_refused(self):
        self.company_templates(mine=template(owner="person", start_in_days=0))
        with mock.patch.dict(os.environ, {"STATION_PERSON": "mallory"}):
            code, _, err = self.run_seed("plan", "--home", "company")
        self.assertEqual(code, 2)
        self.assertIn("mallory", err)


class DatesTest(SeedFixture):
    def test_start_and_due_are_counted_from_the_day_of_creation(self):
        self.company_templates(a=template(start_in_days=7, due_in_days=14), b=template('"B"', due_in_days=3))
        self.run_seed("apply", "--home", "company")
        a = header_of(self.root / "company/tasks/a.md")
        self.assertEqual((a["start"], a["due"]), ("2026-11-02", "2026-11-09"))
        b = header_of(self.root / "company/tasks/b.md")
        self.assertEqual(b["due"], "2026-10-29")
        self.assertNotIn("start", b)

    def test_without_start_in_days_the_task_has_no_start_and_goes_to_the_pool(self):
        self.company_templates(pool=template())
        _, out, _ = self.run_seed("plan", "--home", "company")
        self.assertIn("no dates (the pool)", out)
        self.run_seed("apply", "--home", "company")
        header = header_of(self.root / "company/tasks/pool.md")
        self.assertNotIn("start", header)
        self.assertNotIn("due", header)
        self.assertEqual(header["status"], "todo")

    def test_start_in_days_zero_starts_today(self):
        self.company_templates(now=template(start_in_days=0))
        self.run_seed("apply", "--home", "company")
        self.assertEqual(header_of(self.root / "company/tasks/now.md")["start"], TODAY)


class CheckTest(SeedFixture):
    def test_check_is_zero_when_nothing_waits(self):
        code, out, _ = self.run_seed("check")
        self.assertEqual(code, 0)
        self.assertIn("NONE", out)

    def test_check_is_one_when_templates_wait_and_zero_after_apply(self):
        self.company_templates(first=template(start_in_days=0), second=template('"S"'))
        code, out, _ = self.run_seed("check", "--home", "company")
        self.assertEqual(code, 1)
        self.assertIn("WAITING 2 seed task(s): company 2", out)
        self.assertEqual(self.tasks(), [])
        self.run_seed("apply", "--home", "company")
        self.assertEqual(self.run_seed("check", "--home", "company")[0], 0)

    def test_check_is_zero_for_a_made_task_stored_with_crlf(self):
        self.company_templates(first=template(start_in_days=0), second=template('"S"'))
        self.run_seed("apply", "--home", "company")
        for made in self.tasks():
            with_crlf(made)
        code, out, err = self.run_seed("check", "--home", "company")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("NONE", out)

    def test_check_waits_for_a_template_beside_a_made_task_stored_with_crlf(self):
        self.company_templates(first=template(start_in_days=0))
        self.run_seed("apply", "--home", "company")
        with_crlf(self.root / "company/tasks/first.md")
        self.company_templates(second=template('"Second"', start_in_days=2))
        code, out, err = self.run_seed("check", "--home", "company")
        self.assertEqual((code, err), (1, ""))
        self.assertIn("WAITING 1 seed task(s): company 1", out)

    def test_check_counts_each_home(self):
        self.company_templates(first=template(start_in_days=0))
        self.write(f"{DEPARTMENT}/seed-tasks/intro.md", template('"D"', start_in_days=2))
        code, out, _ = self.run_seed("check")
        self.assertEqual(code, 1)
        self.assertIn("company 1, ALPHA 1", out)

    def test_check_is_two_for_an_invalid_template(self):
        self.company_templates(broken=template(title=None))
        code, _, err = self.run_seed("check", "--home", "company")
        self.assertEqual(code, 2)
        self.assertIn("broken.md", err)

    def test_check_waits_even_when_the_station_has_no_person(self):
        self.company_templates(mine=template(owner="person", start_in_days=0))
        self.assertEqual(self.run_seed("check", "--home", "company")[0], 1)

    def test_an_unreadable_contract_is_two(self):
        self.schema_path.write_text("id_prefix: [unclosed", encoding="utf-8")
        code, _, err = self.run_seed("check")
        self.assertEqual(code, 2)
        self.assertIn("task contract", err)


class InvalidTemplateTest(SeedFixture):
    def assert_refused(self, text, *needles):
        self.company_templates(bad=text)
        code, out, err = self.run_seed("plan", "--home", "company")
        self.assertEqual(code, 2, out + err)
        self.assertIn("tools/tasks/seed/company/bad.md", err)
        for needle in needles:
            self.assertIn(needle, err)
        self.assertNotIn("WOULD-CREATE", out)

    def test_no_title(self):
        self.assert_refused(template(title=None), "`title`")

    def test_no_owner(self):
        self.assert_refused(template(owner=None), "`owner`")

    def test_a_field_outside_the_list(self):
        self.assert_refused(template(color="red"), "`color`", "not allowed")

    def test_a_field_only_the_tool_sets(self):
        self.assert_refused(template(id="TST-9"), "`id`", "set by the tool")
        self.assert_refused(template(start="2026-11-01"), "`start`", "start_in_days")

    def test_start_in_days_not_a_number(self):
        self.assert_refused(template(start_in_days="soon"), "`start_in_days: soon`", "whole number")

    def test_start_in_days_written_as_text_or_negative_or_fractional(self):
        self.assert_refused(template(start_in_days='"7"'), "whole number")
        self.assert_refused(template(start_in_days=-1), "whole number")
        self.assert_refused(template(start_in_days=1.5), "whole number")

    def test_due_before_start(self):
        self.assert_refused(template(start_in_days=10, due_in_days=2), "before `start_in_days")

    def test_priority_outside_the_contract(self):
        self.assert_refused(template(priority="whenever"), "`priority: whenever`")

    def test_owner_outside_the_contract(self):
        self.assert_refused(template(owner="mallory"), "`owner: mallory`")

    def test_no_header(self):
        self.assert_refused("Just text, no header.\n", "no YAML header")

    def test_an_invalid_template_does_not_stop_a_valid_one(self):
        self.company_templates(bad=template(title=None), good=template('"Good"', start_in_days=0))
        code, out, err = self.run_seed("apply", "--home", "company")
        self.assertEqual(code, 2)
        self.assertIn("CREATED company/tasks/good.md TST-1", out)
        self.assertTrue((self.root / "company/tasks/good.md").is_file())
        self.assertFalse((self.root / "company/tasks/bad.md").exists())


class TemplatesOptionTest(SeedFixture):
    def test_a_folder_of_templates_and_an_entity_from_the_callers_data(self):
        self.write(f"{DEPARTMENT}/data/first-steps/ready.md", template('"From the box"', start_in_days=1, due_in_days=6))
        code, out, err = self.run_seed("apply", "--templates", f"{DEPARTMENT}/data/first-steps", "--home", DEPARTMENT)
        self.assertEqual(code, 0, err)
        self.assertIn(f"CREATED {DEPARTMENT}/tasks/ready.md TST-1", out)
        header = header_of(self.root / DEPARTMENT / "tasks/ready.md")
        self.assertEqual(header["source"], f"seed:{DEPARTMENT}/data/first-steps/ready.md")
        self.assertEqual((header["start"], header["due"]), ("2026-10-27", "2026-11-01"))
        code, out, _ = self.run_seed("apply", "--templates", f"{DEPARTMENT}/data/first-steps", "--home", DEPARTMENT)
        self.assertIn("apply: 0 created, 1 already made", out)

    def test_the_entity_may_be_a_project_found_by_its_folder_name(self):
        self.write(f"{DEPARTMENT}/data/steps/ready.md", template('"For a project"'))
        code, out, err = self.run_seed("apply", "--templates", f"{DEPARTMENT}/data/steps", "--home", "BETA")
        self.assertEqual(code, 0, err)
        self.assertIn(f"CREATED {DEPARTMENT}/projects/BETA/tasks/ready.md TST-1", out)

    def test_templates_may_serve_the_company(self):
        self.write("somewhere/steps/ready.md", template('"For the company"'))
        code, out, err = self.run_seed("apply", "--templates", "somewhere/steps", "--home", "company")
        self.assertEqual(code, 0, err)
        self.assertIn("CREATED company/tasks/ready.md TST-1", out)

    def test_templates_need_a_single_entity(self):
        self.write("somewhere/steps/ready.md", template())
        code, _, err = self.run_seed("plan", "--templates", "somewhere/steps")
        self.assertEqual(code, 2)
        self.assertIn("--home <entity>", err)

    def test_templates_outside_the_repository_are_refused(self):
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()
        (outside / "ready.md").write_text(template(), encoding="utf-8")
        code, _, err = self.run_seed("plan", "--templates", str(outside), "--home", "company")
        self.assertEqual(code, 2)
        self.assertIn("outside the repository", err)

    def test_a_missing_templates_folder_is_an_error(self):
        code, _, err = self.run_seed("check", "--templates", "no/such/folder", "--home", "company")
        self.assertEqual(code, 2)
        self.assertIn("no such folder", err)

    def test_an_entity_that_is_not_one_is_an_error(self):
        self.write("somewhere/steps/ready.md", template())
        code, _, err = self.run_seed("plan", "--templates", "somewhere/steps", "--home", "somewhere")
        self.assertEqual(code, 2)
        self.assertIn("not an entity", err)


class NumbersFromTheOriginTest(SeedFixture):
    def make_origin_ahead(self, number: int):
        """The repository pushed to a bare origin, then a second clone pushes a task numbered `number`."""
        self.init_git()
        self.write("company/tasks/mine.md", task("TST-2", '"Mine"'))
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "start")
        origin = Path(self.tmp.name) / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True, capture_output=True)
        git(self.root, "remote", "add", "origin", str(origin))
        git(self.root, "push", "-q", "origin", "main")
        other = Path(self.tmp.name) / "other"
        subprocess.run(["git", "clone", "-q", str(origin), str(other)], check=True, capture_output=True)
        (other / DEPARTMENT / "tasks").mkdir(parents=True)
        (other / DEPARTMENT / "tasks" / "far.md").write_text(task(f"TST-{number}", '"Far ahead"'), encoding="utf-8")
        git(other, "add", "-A")
        git(other, "commit", "-q", "-m", "a task from the other station")
        git(other, "push", "-q", "origin", "main")

    def test_a_fetch_brings_the_numbers_taken_on_the_origin(self):
        self.make_origin_ahead(40)
        self.company_templates(first=template(start_in_days=0), second=template('"S"', start_in_days=1))
        code, out, err = self.run_seed("plan", "--home", "company", no_fetch=False)
        self.assertEqual(code, 0, err)
        self.assertIn("company/tasks/first.md TST-41", out)
        self.assertIn("company/tasks/second.md TST-42", out)
        self.assertIn("numbers: working tree, HEAD and origin/main (fetched)", out)

    def test_without_a_fetch_the_last_fetch_is_used(self):
        self.make_origin_ahead(40)
        self.company_templates(first=template(start_in_days=0))
        _, out, _ = self.run_seed("plan", "--home", "company", no_fetch=True)
        self.assertIn("company/tasks/first.md TST-3", out)
        self.assertIn("not refreshed", out)

    def test_apply_pushes_nothing_and_commits_nothing(self):
        self.make_origin_ahead(40)
        self.company_templates(first=template(start_in_days=0))
        def ask(*args):
            return subprocess.run(["git", "-C", str(self.root), *args], capture_output=True, text=True,
                                  encoding="utf-8").stdout

        head, remote = ask("rev-parse", "HEAD"), ask("ls-remote", "origin", "main")
        code, _, err = self.run_seed("apply", "--home", "company", no_fetch=False)
        self.assertEqual(code, 0, err)
        self.assertEqual(ask("rev-parse", "HEAD"), head)
        self.assertEqual(ask("ls-remote", "origin", "main"), remote)
        self.assertIn("company/tasks/first.md", ask("status", "--short"))

    def test_no_origin_means_the_working_tree_alone(self):
        self.init_git()
        self.company_templates(first=template(start_in_days=0))
        code, out, err = self.run_seed("plan", "--home", "company", no_fetch=False)
        self.assertEqual(code, 0, err)
        self.assertIn("TST-1", out)
        self.assertIn("working tree \u2014 no remote `origin`", out)

    def test_an_origin_that_cannot_be_fetched_is_a_note_not_a_failure(self):
        self.init_git()
        git(self.root, "remote", "add", "origin", str(Path(self.tmp.name) / "does-not-exist.git"))
        self.company_templates(first=template(start_in_days=0))
        code, out, err = self.run_seed("plan", "--home", "company", no_fetch=False)
        self.assertEqual(code, 0, err)
        self.assertIn("TST-1", out)
        self.assertIn("no `origin/main` to read (fetch failed", out)


class ShippedTemplatesTest(SeedFixture):
    """The templates the foundation ships are valid under a contract of the neutral shape."""

    def test_the_shipped_company_templates_are_all_valid_and_their_dates_are_as_planned(self):
        files = sorted(SHIPPED_COMPANY_TEMPLATES.glob("*.md"))
        self.assertTrue(files, "no shipped company templates found")
        for f in files:
            self.write(f"{COMPANY_TEMPLATES}/{f.name}", f.read_text(encoding="utf-8"))
        with mock.patch.dict(os.environ, {"STATION_PERSON": "alice"}):
            code, out, err = self.run_seed("plan", "--home", "company")
        self.assertEqual(code, 0, err)
        self.assertIn(f"plan: {len(files)} to create, 0 already made, 0 refused", out)
        by_slug = {}
        for line in out.splitlines():
            if line.startswith("WOULD-CREATE"):
                path = line.split()[1]
                by_slug[Path(path).stem] = out.split(line, 1)[1].splitlines()[1]
        starts = {"describe-the-company-for-the-system": "start 2026-10-26",
                  "start-01-daily-report-and-first-own-task": "start 2026-10-26",
                  "start-02-close-the-session-and-share-changes": "start 2026-10-26",
                  "start-03-create-the-first-department": "start 2026-10-27",
                  "start-04-take-in-the-first-material": "start 2026-10-28",
                  "start-05-record-the-first-decision": "start 2026-10-29",
                  "start-06-confirm-the-company-description": "start 2026-10-29",
                  "start-07-plan-the-first-night": "start 2026-10-31",
                  "start-08-record-the-first-skill-lesson": "start 2026-11-02",
                  "check-separate-repository-for-a-business-line": "start 2026-11-02",
                  "start-09-check-for-tool-updates": "start 2026-11-05",
                  "system-review-after-two-weeks": "start 2026-11-09",
                  "brand-deeper-than-the-website": "start 2026-10-30"}  # the templates this version ships
        self.assertEqual(sorted(by_slug), sorted(starts))
        for slug, expected in starts.items():
            self.assertIn(expected, by_slug[slug], slug)

    def test_the_shipped_templates_keep_to_what_a_template_may_say(self):
        for f in sorted(SHIPPED_COMPANY_TEMPLATES.glob("*.md")):
            text = f.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("---\n"), f.name)
            header = yaml.safe_load(text.split("---\n", 2)[1])
            self.assertLessEqual(set(header), set(seed.ALLOWED_FIELDS), f.name)
            self.assertEqual(header["owner"], "person", f.name)
            self.assertNotIn("](", text, f"{f.name}: a relative link would break where the task is made")


class VendorRepositoryTest(SeedFixture):
    """The vendor's repository (the template-update marker) makes no seed tasks: they are for clients."""

    def setUp(self):
        super().setUp()
        self.write("tools/template-update/source-repository.md", "# The source repository\n")
        self.company_templates(first=template(start_in_days=0))

    def test_plan_apply_and_check_create_nothing_and_exit_zero(self):
        for command in ("plan", "apply", "check"):
            code, out, err = self.run_seed(command, "--home", "company")
            self.assertEqual(code, 0, (command, err))
            self.assertIn("vendor's repository", out)
            self.assertEqual(out.strip().count("\n"), 0, out)
        self.assertEqual(self.tasks(), [])

    def test_force_vendor_runs_as_anywhere_else(self):
        code, out, err = self.run_seed("apply", "--home", "company", "--force-vendor")
        self.assertEqual(code, 0, err)
        self.assertIn("CREATED company/tasks/first.md TST-1", out)


class EntityRandomTest(SeedFixture):
    """`id_scheme: entity-random` — each task drawn under the prefix of the entity that receives it."""

    def setUp(self):
        super().setUp()
        schema = yaml.safe_load(self.schema_path.read_text(encoding="utf-8"))
        schema["id_scheme"] = "entity-random"
        self.schema_path.write_text(yaml.safe_dump(schema, allow_unicode=True), encoding="utf-8")
        self.write("company/company.yaml", "prefix: org\n")
        self.write(f"{DEPARTMENT}/box.yaml", "name: ALPHA\nprefix: alpha\n")
        patcher = mock.patch.object(id_alloc, "RNG", random.Random(7))
        patcher.start()
        self.addCleanup(patcher.stop)

    def created(self, out) -> dict:
        return {Path(line.split()[1]).stem: line.split()[2] for line in out.splitlines() if line.startswith("CREATED")}

    def test_company_and_department_tasks_get_their_own_prefix(self):
        self.company_templates(first=template(start_in_days=0), second=template('"Second"', start_in_days=1))
        self.write(f"{DEPARTMENT}/seed-tasks/intro.md", template('"Department start"', start_in_days=2))
        code, out, err = self.run_seed("apply")
        self.assertEqual(code, 0, err)
        ids = self.created(out)
        self.assertRegex(ids["first"], r"^org-[1-9]\d{3}$")
        self.assertRegex(ids["second"], r"^org-[1-9]\d{3}$")
        self.assertNotEqual(ids["first"], ids["second"])
        self.assertRegex(ids["intro"], r"^alpha-[1-9]\d{3}$")
        self.assertEqual(header_of(self.root / "company/tasks/first.md")["id"], ids["first"])
        index = (self.root / "context/tasks/_index.md").read_text(encoding="utf-8")
        self.assertIn(f"`{ids['intro']}`", index)

    def test_a_project_template_takes_its_departments_prefix(self):
        self.write("ext/start.md", template('"Project start"', start_in_days=0))
        code, out, err = self.run_seed("apply", "--home", f"{DEPARTMENT}/projects/BETA", "--templates", "ext")
        self.assertEqual(code, 0, err)
        self.assertRegex(self.created(out)["start"], r"^alpha-\d{4}$")

    def test_a_department_with_a_number_prefix_seeds_under_it_and_its_projects_follow(self):
        self.write(f"{DEPARTMENT}/box.yaml", "name: ALPHA\nprefix: alpha\nnumber_prefix: sales\n")
        self.write(f"{DEPARTMENT}/seed-tasks/intro.md", template('"Department start"', start_in_days=0))
        self.write("ext/start.md", template('"Project start"', start_in_days=0))
        code, out, err = self.run_seed("apply", "--home", DEPARTMENT)
        self.assertEqual(code, 0, err)
        self.assertRegex(self.created(out)["intro"], r"^sales-[1-9]\d{3}$")
        code, out, err = self.run_seed("apply", "--home", f"{DEPARTMENT}/projects/BETA", "--templates", "ext")
        self.assertEqual(code, 0, err)
        self.assertRegex(self.created(out)["start"], r"^sales-[1-9]\d{3}$")

    def test_a_bad_number_prefix_refuses_the_departments_templates_and_names_the_key(self):
        self.write(f"{DEPARTMENT}/box.yaml", 'name: ALPHA\nprefix: alpha\nnumber_prefix: "Sales"\n')
        self.write(f"{DEPARTMENT}/seed-tasks/intro.md", template('"Department start"', start_in_days=0))
        code, _, err = self.run_seed("apply", "--home", DEPARTMENT)
        self.assertEqual(code, 2)
        self.assertIn("number_prefix", err)
        self.assertIn(f"{DEPARTMENT}/box.yaml", err)
        self.assertEqual(self.tasks(), [])

    def test_an_entity_without_a_prefix_refuses_its_templates_and_names_the_file(self):
        (self.root / "company/company.yaml").write_text("processes: []\n", encoding="utf-8")
        self.company_templates(first=template(start_in_days=0))
        code, _, err = self.run_seed("apply", "--home", "company")
        self.assertEqual(code, 2)
        self.assertIn("no identifier", err)
        self.assertIn("company/company.yaml", err)
        self.assertEqual(self.tasks(), [])

    def test_plan_names_the_number_apply_gives(self):
        self.company_templates(first=template(start_in_days=0))
        _, planned, _ = self.run_seed("plan", "--home", "company")
        _, made, _ = self.run_seed("apply", "--home", "company")
        number = header_of(self.root / "company/tasks/first.md")["id"]
        self.assertIn(f"WOULD-CREATE company/tasks/first.md {number}", planned)
        self.assertIn(f"CREATED company/tasks/first.md {number}", made)

    def test_a_taken_number_is_drawn_again(self):
        # The number the seeded draw would give first — taken by an archived task.
        first = id_alloc.draw("org", set(), random.Random(f"seed:{COMPANY_TEMPLATES}/first.md|{TODAY}"))
        self.write("company/tasks/_archive/old.md", task(first, status="done", closed="2026-09-02"))
        self.company_templates(first=template(start_in_days=0))
        code, _, err = self.run_seed("apply", "--home", "company")
        self.assertEqual(code, 0, err)
        made = header_of(self.root / "company/tasks/first.md")["id"]
        self.assertRegex(made, r"^org-\d{4}$")
        self.assertNotEqual(made, first)


if __name__ == "__main__":
    unittest.main()
