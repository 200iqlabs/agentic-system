"""Tests for the two shapes of a task identifier and the drawn one — run with
`tools/py -m unittest tools/tasks/test_id_alloc.py`.

task_header.py holds the shapes, id_alloc.py where a new identifier's prefix comes from and the
draw, regen.py `next_id` / `--next-id` hands one out in the contract's `id_scheme`. Each case builds
a throwaway repository: the neutral task contract with a company and one department.
"""

import io
import os
import random
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
NEUTRAL_SCHEMA = REPO / "tools" / "_neutral" / "tools" / "tasks" / "schema.yaml"
sys.path.insert(0, str(HERE))
import id_alloc  # noqa: E402
import regen  # noqa: E402
import task_header  # noqa: E402

DEPARTMENT = "departments/ALPHA"


def task(task_id: str, **fields) -> str:
    values = {"id": task_id, "title": '"T"', "owner": "alice", "status": "todo", "priority": "normal",
              "created": "2026-10-01", **fields}
    return "---\n" + "".join(f"{k}: {v}\n" for k, v in values.items()) + "---\n\nBody.\n"


class Shapes(unittest.TestCase):
    def test_either_shape_whatever_the_scheme(self):
        rx = task_header.id_re("LABS")
        for good in ("LABS-1", "LABS-1149", "org-4821", "acme-1000", "example-department-9999", "a1-0042"):
            self.assertTrue(rx.match(good), good)
        for bad in ("LABS-", "labs-x", "org-482", "org-48210", "Org-4821", "org-sales-48-1234", "OS-4",
                    "-4821", "4821", "org_x-4821"):
            self.assertFalse(rx.match(bad), bad)

    def test_without_a_prefix_only_the_drawn_shape(self):
        rx = task_header.id_re(None)
        self.assertTrue(rx.match("org-4821"))
        self.assertFalse(rx.match("REPO-12"))

    def test_the_sequential_number_ignores_a_drawn_id(self):
        self.assertEqual(task_header.sequential_number("LABS-12", "LABS"), 12)
        self.assertIsNone(task_header.sequential_number("org-4821", "LABS"))
        self.assertIsNone(task_header.sequential_number("LABS-12", None))

    def test_the_scheme_is_sequential_by_default_and_a_typo_is_refused(self):
        self.assertEqual(task_header.id_scheme({}), "sequential")
        self.assertEqual(task_header.id_scheme({"id_scheme": "entity-random"}), "entity-random")
        with self.assertRaises(ValueError):
            task_header.id_scheme({"id_scheme": "random"})

    def test_in_prose_only_the_declared_prefixes_count(self):
        rx = re.compile(task_header.text_id_pattern("LABS", ["org", "example-department", "department"]))
        text = ("LABS-12, org-4821 and example-department-1307; not iso-8601, not xorg-4821, not "
                "org-48210, not 2026-10-25-org-4821, not org-4821-b")
        self.assertEqual([m.group(1) for m in rx.finditer(text)], ["LABS-12", "org-4821", "example-department-1307"])
        slug = re.compile(task_header.text_id_pattern(None, ["org"], after_hyphen=True))
        self.assertEqual([m.group(1) for m in slug.finditer("2026-10-25-review-org-4821")], ["org-4821"])

    def test_the_copies_of_the_shape_keep_to_it(self):
        """Tools that recognise an id without importing task_header carry the shape as a copy; a copy
        that drifts would read a different set of ids than the generator writes."""
        copies = ("tools/events/ledger.py", "tools/decisions/decisions.py", "tools/sync-git/resolve.py",
                  # schemas the copy sits in as a `pattern:` (YAML single quotes keep the `\d` as written)
                  "tools/events/schema.yaml",)
        for rel in (r for r in copies if (REPO / r).exists()):  # the copies this version carries
            self.assertIn(task_header.ENTITY_RANDOM_SHAPE, (REPO / rel).read_text(encoding="utf-8"), rel)


class Repo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        schema = yaml.safe_load(NEUTRAL_SCHEMA.read_text(encoding="utf-8"))
        schema.pop("template_example_entity", None)
        schema["entity_roots"] = []
        schema["departments"] = {"roots": ["departments"], "marker": "box.yaml", "projects_dir": "projects"}
        schema["company"] = "company"
        schema["id_prefix"] = "TST"
        self.schema = schema
        self.write("company/status.md", "# Firma\n")
        self.write("company/company.yaml", "prefix: org\n")
        self.write(f"{DEPARTMENT}/box.yaml", "name: ALPHA\nprefix: alpha\n")
        self.write(f"{DEPARTMENT}/projects/BETA/status.md", "# Beta\n")
        self.save_schema()
        rng = mock.patch.object(id_alloc, "RNG", random.Random(3))
        rng.start()
        self.addCleanup(rng.stop)

    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def save_schema(self, **over) -> None:
        self.schema.update(over)
        self.schema_path = self.write("tools/tasks/schema.yaml", yaml.safe_dump(self.schema, allow_unicode=True))

    def prefix(self, entity: str) -> str:
        return id_alloc.entity_prefix(self.root, self.schema, self.root / entity)


class EntityPrefix(Repo):
    def test_company_department_project(self):
        self.assertEqual(self.prefix("company"), "org")
        self.assertEqual(self.prefix(DEPARTMENT), "alpha")
        self.assertEqual(self.prefix(f"{DEPARTMENT}/projects/BETA"), "alpha")

    def test_a_missing_prefix_is_refused_naming_the_file(self):
        self.write("company/company.yaml", "processes: []\n")
        with self.assertRaisesRegex(id_alloc.IdError, r"company/company\.yaml"):
            self.prefix("company")
        self.write(f"{DEPARTMENT}/box.yaml", "name: ALPHA\n")
        with self.assertRaisesRegex(id_alloc.IdError, r"departments/ALPHA/box\.yaml"):
            self.prefix(DEPARTMENT)

    def test_a_prefix_that_is_not_a_lowercase_word_is_refused(self):
        self.write("company/company.yaml", "prefix: Org\n")
        with self.assertRaisesRegex(id_alloc.IdError, "lowercase"):
            self.prefix("company")

    def test_the_registry_takes_the_foundation_prefix(self):
        with self.assertRaisesRegex(id_alloc.IdError, "foundation_prefix"):
            self.prefix("context/tasks")
        self.save_schema(foundation_prefix="sa")
        self.assertEqual(self.prefix("context/tasks"), "sa")
        self.assertEqual(self.prefix("context"), "sa")

    def test_a_folder_that_is_no_entity_is_refused(self):
        with self.assertRaises(id_alloc.IdError):
            self.prefix("elsewhere")
        with self.assertRaises(id_alloc.IdError):
            self.prefix(f"{DEPARTMENT}/data")

    def test_known_prefixes(self):
        self.save_schema(foundation_prefix="sa")
        self.assertEqual(sorted(id_alloc.known_prefixes(self.root, self.schema)), ["alpha", "org", "sa"])


class NumberPrefix(Repo):
    """`number_prefix` in a department's marker: the numbers say one word, the skills and roles another."""

    def marker(self, *lines: str) -> None:
        self.write(f"{DEPARTMENT}/box.yaml", "\n".join(["name: ALPHA", *lines, ""]))

    def test_number_prefix_wins_over_prefix_and_projects_and_collections_inherit_it(self):
        self.marker("prefix: alpha", "number_prefix: sales", "collections:", "  clients:", "    shape: folder")
        self.write(f"{DEPARTMENT}/clients/GAMMA/status.md", "# Gamma\n")
        self.assertEqual(self.prefix(DEPARTMENT), "sales")
        self.assertEqual(self.prefix(f"{DEPARTMENT}/projects/BETA"), "sales")
        self.assertEqual(self.prefix(f"{DEPARTMENT}/clients/GAMMA"), "sales")

    def test_without_the_key_or_with_it_empty_the_prefix_stands(self):
        self.marker("prefix: alpha")
        self.assertEqual(self.prefix(DEPARTMENT), "alpha")
        self.marker("prefix: alpha", "number_prefix:")
        self.assertEqual(self.prefix(DEPARTMENT), "alpha")
        self.assertEqual(self.prefix(f"{DEPARTMENT}/projects/BETA"), "alpha")

    def test_the_number_prefix_alone_is_enough(self):
        self.marker("number_prefix: sales")
        self.assertEqual(self.prefix(DEPARTMENT), "sales")

    def test_the_company_and_other_departments_are_untouched(self):
        self.marker("prefix: alpha", "number_prefix: sales")
        self.write("departments/OMEGA/box.yaml", "name: OMEGA\nprefix: omega\n")
        self.assertEqual(self.prefix("company"), "org")
        self.assertEqual(self.prefix("departments/OMEGA"), "omega")

    def test_a_value_that_is_not_a_lowercase_word_is_refused_not_replaced_by_the_prefix(self):
        for bad in ('"Sales"', '"sales_x"', '"1sales"', '"sales-"', '"sa les"', "42", "true"):
            self.marker("prefix: alpha", f"number_prefix: {bad}")
            with self.assertRaisesRegex(id_alloc.IdError, "lowercase", msg=bad) as caught:
                self.prefix(DEPARTMENT)
            self.assertIn("number_prefix", str(caught.exception), bad)
            self.assertIn("departments/ALPHA/box.yaml", str(caught.exception), bad)
            with self.assertRaises(id_alloc.IdError, msg=bad):
                self.prefix(f"{DEPARTMENT}/projects/BETA")

    def test_a_word_joined_by_hyphens_is_a_prefix(self):
        self.marker("prefix: alpha", "number_prefix: sales-box")
        self.assertEqual(self.prefix(DEPARTMENT), "sales-box")

    def test_known_prefixes_carry_the_number_prefix_not_the_skills(self):
        self.save_schema(foundation_prefix="sa")
        self.marker("prefix: alpha", "number_prefix: sales")
        self.assertEqual(sorted(id_alloc.known_prefixes(self.root, self.schema)), ["org", "sa", "sales"])
        self.marker("prefix: alpha", 'number_prefix: "Sales"')
        self.assertEqual(sorted(id_alloc.known_prefixes(self.root, self.schema)), ["org", "sa"])

    def test_a_bad_value_is_a_setup_gap_under_entity_random_only(self):
        self.marker("prefix: alpha", 'number_prefix: "Sales"')
        self.save_schema(id_scheme="entity-random")
        gap = id_alloc.setup_gap(self.root, self.schema)
        self.assertIn("number_prefix", gap)
        self.assertIn("departments/ALPHA/box.yaml", gap)
        self.save_schema(id_scheme="sequential")
        self.assertIsNone(id_alloc.setup_gap(self.root, self.schema))
        self.marker("prefix: alpha", "number_prefix: sales")
        self.save_schema(id_scheme="entity-random")
        self.assertIsNone(id_alloc.setup_gap(self.root, self.schema))

    def run_prefixes(self):
        return subprocess.run([sys.executable, str(HERE / "id_alloc.py"), "prefixes", "--root", str(self.root),
                               "--schema", str(self.schema_path)], capture_output=True, text=True,
                              encoding="utf-8")

    def test_the_prefixes_command_says_which_key_each_department_prefix_came_from(self):
        self.write(f"{DEPARTMENT}/box.yaml", "name: ALPHA\nprefix: alpha\nnumber_prefix: sales\n")
        self.write("departments/OMEGA/box.yaml", "name: OMEGA\nprefix: omega\n")
        done = self.run_prefixes()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(sorted(done.stdout.splitlines()), sorted([
            "org\tcompany/company.yaml",
            "sales\tdepartments/ALPHA/box.yaml (number_prefix)",
            "omega\tdepartments/OMEGA/box.yaml (prefix)"]))
        self.assertEqual(done.stderr, "")

    def run_command(self, command: str):
        return subprocess.run([sys.executable, str(HERE / "id_alloc.py"), command, "--root", str(self.root),
                               "--schema", str(self.schema_path)], capture_output=True, text=True,
                              encoding="utf-8")

    def test_two_departments_under_one_number_prefix_are_a_conflict_whatever_the_scheme(self):
        """The case that prompted the check: a department's `number_prefix` equal to another department's
        `prefix` (their numbers would both start with that word)."""
        self.write(f"{DEPARTMENT}/box.yaml", "name: ALPHA\nprefix: alpha\nnumber_prefix: omega\n")
        self.write("departments/OMEGA/box.yaml", "name: OMEGA\nprefix: omega\n")
        for scheme in ("sequential", "entity-random"):
            self.save_schema(id_scheme=scheme)
            done = self.run_prefixes()
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("prefix `omega` is declared more than once", done.stderr, scheme)
            self.assertIn("departments/ALPHA/box.yaml (number_prefix)", done.stderr, scheme)
            self.assertIn("departments/OMEGA/box.yaml (prefix)", done.stderr, scheme)
            checked = self.run_command("check")
            self.assertEqual(checked.returncode, 1, scheme)
            self.assertIn("prefix `omega` is declared more than once", checked.stdout, scheme)
            self.assertIn("number_prefix", checked.stdout, scheme)
            self.assertIn("declared more than once", id_alloc.setup_gap(self.root, self.schema), scheme)
        self.write(f"{DEPARTMENT}/box.yaml", "name: ALPHA\nprefix: alpha\nnumber_prefix: sales\n")
        for scheme in ("sequential", "entity-random"):
            self.save_schema(id_scheme=scheme)
            self.assertEqual(self.run_prefixes().stderr, "", scheme)
            self.assertEqual(self.run_command("check").returncode, 0, scheme)
            self.assertIsNone(id_alloc.setup_gap(self.root, self.schema), scheme)

    def test_a_department_under_the_companys_or_the_foundations_prefix_is_a_conflict_too(self):
        self.write(f"{DEPARTMENT}/box.yaml", "name: ALPHA\nprefix: alpha\nnumber_prefix: org\n")
        self.assertIn("`org`", id_alloc.setup_gap(self.root, self.schema))
        self.write(f"{DEPARTMENT}/box.yaml", "name: ALPHA\nprefix: alpha\nnumber_prefix: sa\n")
        self.assertIsNone(id_alloc.setup_gap(self.root, self.schema))
        self.save_schema(foundation_prefix="sa")
        self.assertIn("task contract (foundation_prefix)", id_alloc.setup_gap(self.root, self.schema))

    def test_a_bad_value_is_reported_by_the_prefixes_command_and_left_out(self):
        self.write(f"{DEPARTMENT}/box.yaml", 'name: ALPHA\nprefix: alpha\nnumber_prefix: "Sales"\n')
        done = self.run_prefixes()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.splitlines(), ["org\tcompany/company.yaml"])
        self.assertIn("number_prefix", done.stderr)


class Draw(unittest.TestCase):
    def test_draws_four_digits_without_a_leading_zero_and_skips_what_is_taken(self):
        first = id_alloc.draw("org", set(), random.Random(1))
        self.assertRegex(first, r"^org-[1-9]\d{3}$")
        second = id_alloc.draw("org", {first}, random.Random(1))
        self.assertNotEqual(first, second)

    def test_a_full_prefix_ends_in_an_error_after_the_limit(self):
        taken = {f"org-{n}" for n in range(id_alloc.LOW, id_alloc.HIGH + 1)}
        with self.assertRaisesRegex(id_alloc.IdError, "9000 of 9000"):
            id_alloc.draw("org", taken, random.Random(1), attempts=50)

    def test_a_redraw_keeps_the_prefix(self):
        self.assertTrue(id_alloc.redraw("example-department-1307", {"example-department-1307"},
                                        random.Random(2)).startswith("example-department-"))


class SetupGap(Repo):
    def test_sequential_needs_its_own_prefix(self):
        self.save_schema(id_prefix="REPO")
        self.assertIn("REPO", id_alloc.setup_gap(self.root, self.schema))
        self.save_schema(id_prefix="ACME")
        self.assertIsNone(id_alloc.setup_gap(self.root, self.schema))

    def test_entity_random_needs_the_companys_prefix_not_id_prefix(self):
        self.save_schema(id_scheme="entity-random", id_prefix="REPO")
        self.assertIsNone(id_alloc.setup_gap(self.root, self.schema))
        self.write("company/company.yaml", "processes: []\n")
        self.assertIn("company/company.yaml", id_alloc.setup_gap(self.root, self.schema))

    def test_the_command_line_exits_one_with_the_gap(self):
        self.save_schema(id_scheme="entity-random")
        self.write("company/company.yaml", "processes: []\n")
        done = subprocess.run([sys.executable, str(HERE / "id_alloc.py"), "check", "--root", str(self.root),
                               "--schema", str(self.schema_path)], capture_output=True, text=True,
                              encoding="utf-8")
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn("company/company.yaml", done.stdout)
        self.write("company/company.yaml", "prefix: org\n")
        done = subprocess.run([sys.executable, str(HERE / "id_alloc.py"), "check", "--root", str(self.root),
                               "--schema", str(self.schema_path)], capture_output=True, text=True,
                              encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("org-NNNN", done.stdout)


class NextId(Repo):
    def configure(self, **over):
        self.save_schema(**over)
        regen.errors.clear()
        regen.configure(self.root, self.schema_path)

    def cli(self, *extra) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        argv = sys.argv
        sys.argv = ["regen.py", "--root", str(self.root), "--schema", str(self.schema_path), "--next-id", *extra]
        try:
            with redirect_stdout(out), redirect_stderr(err):
                code = regen.main()
        finally:
            sys.argv = argv
        return code, out.getvalue(), err.getvalue()

    def test_sequential_counts_the_series_only(self):
        self.write("company/tasks/a.md", task("TST-4"))
        self.write("company/tasks/_archive/b.md", task("org-9999", status="done", closed="2026-10-02"))
        self.configure()
        self.assertEqual(regen.next_id(), "TST-5")
        self.assertEqual(regen.next_id(entity=self.root / "company"), "TST-5")

    def test_entity_random_draws_under_the_entitys_prefix_archives_included(self):
        taken = id_alloc.draw("org", set(), random.Random(3))
        self.write("company/tasks/_archive/old.md", task(taken, status="done", closed="2026-10-02"))
        self.configure(id_scheme="entity-random")
        drawn = regen.next_id(entity="company")
        self.assertRegex(drawn, r"^org-[1-9]\d{3}$")
        self.assertNotEqual(drawn, taken)
        self.assertRegex(regen.next_id(entity=self.root / DEPARTMENT / "projects" / "BETA"), r"^alpha-\d{4}$")

    def test_entity_random_draws_a_department_under_its_number_prefix(self):
        self.write(f"{DEPARTMENT}/box.yaml", "name: ALPHA\nprefix: alpha\nnumber_prefix: sales\n")
        self.configure(id_scheme="entity-random")
        self.assertRegex(regen.next_id(entity=self.root / DEPARTMENT), r"^sales-[1-9]\d{3}$")
        self.assertRegex(regen.next_id(entity=self.root / DEPARTMENT / "projects" / "BETA"), r"^sales-[1-9]\d{3}$")
        self.assertRegex(regen.next_id(entity="company"), r"^org-\d{4}$")

    def test_entity_random_without_an_entity_is_refused_with_the_hint(self):
        self.configure(id_scheme="entity-random")
        code, out, err = self.cli()
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("--entity", err)
        code, out, _ = self.cli("--entity", DEPARTMENT)
        self.assertEqual(code, 0)
        self.assertRegex(out.strip(), r"^alpha-\d{4}$")

    def test_both_shapes_enter_the_index(self):
        self.write("company/tasks/a.md", task("TST-4"))
        self.write("company/tasks/b.md", task("org-4821"))
        self.write("registry/task-index.md", "# Tasks\n\n<!-- AUTO:START -->\n<!-- AUTO:END -->\n")
        self.configure(id_scheme="entity-random", index_path="registry/task-index.md")
        tasks = regen.collect_tasks()
        self.assertEqual(sorted(t["id"] for t in tasks), ["TST-4", "org-4821"])
        self.assertEqual(regen.errors, [])


# --- the numbers spoken for: id_alloc.taken_ids (D1) ------------------------------------------------

ORIGIN_REF = "refs/remotes/origin/main"
GIT_REPO_VARS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_COMMON_DIR",
                 "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_PREFIX", "GIT_CONFIG_COUNT")
NO_WINDOW = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if sys.platform == "win32" else {}


def rmtree(path: Path) -> None:
    import os  # noqa: PLC0415
    import shutil  # noqa: PLC0415
    import stat  # noqa: PLC0415

    def onerror(func, p, _exc):
        os.chmod(p, stat.S_IWRITE)
        func(p)
    shutil.rmtree(path, onerror=onerror)


class GitRepo(unittest.TestCase):
    """A throwaway repository with a bare origin beside it: `main` pushed, so the tip of the origin's
    main branch is `refs/remotes/origin/main`. Personal git settings are kept out (a config file of
    the test's own); line endings are stored as written."""

    CONTRACT = {"id_prefix": "TST", "entity_dir_name": "tasks", "archive_dir": "_archive"}

    def setUp(self):
        import os  # noqa: PLC0415
        self.base = Path(tempfile.mkdtemp(prefix="taken-")).resolve()
        self.addCleanup(rmtree, self.base)
        config = self.base / "gitconfig"
        config.write_text("[user]\n\tname = Test\n\temail = test@example.test\n[init]\n\tdefaultBranch = main\n"
                          "[core]\n\tautocrlf = false\n", encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k not in GIT_REPO_VARS and not k.startswith("GIT_CONFIG_")}
        env.update(GIT_CONFIG_GLOBAL=str(config), GIT_CONFIG_NOSYSTEM="1", LC_ALL="C", GIT_TERMINAL_PROMPT="0")
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = self.base / "repo"
        self.origin = self.base / "origin.git"
        self.git(self.base, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.git(self.base, "init", "-q", "-b", "main", str(self.root))
        self.git(self.root, "remote", "add", "origin", str(self.origin))
        self.contract = dict(self.CONTRACT)
        self.put("company/tasks/first.md", task("TST-1"))
        self.commit("start")
        self.git(self.root, "push", "-q", "origin", "main")
        self.git(self.root, "fetch", "-q", "origin")

    # --- helpers ---------------------------------------------------------------------------------

    def git(self, cwd: Path, *args: str, env: dict | None = None) -> str:
        import os  # noqa: PLC0415
        run_env = dict(os.environ, **(env or {}))
        done = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8",
                              errors="replace", env=run_env, **NO_WINDOW)
        if done.returncode:
            raise AssertionError(f"git {' '.join(args)}: {done.stderr}")
        return done.stdout.strip()

    def put(self, rel: str, text: str, where: Path | None = None) -> Path:
        path = (where or self.root) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return path

    def commit(self, message: str, where: Path | None = None) -> str:
        """Everything in the working tree, committed one second after the previous commit of the case —
        so the commit dates order the revisions the way the case wrote them."""
        where = where or self.root
        self.dates = getattr(self, "dates", 0) + 1
        stamp = f"2026-11-01T10:00:{self.dates:02d}+00:00"
        self.git(where, "add", "-A")
        self.git(where, "commit", "-q", "-m", message, env={"GIT_COMMITTER_DATE": stamp, "GIT_AUTHOR_DATE": stamp})
        return self.git(where, "rev-parse", "HEAD")

    def on_branch(self, branch: str, files: dict[str, str]) -> str:
        """A local branch beside `main` carrying `files`; the working tree comes back to `main`."""
        self.git(self.root, "checkout", "-q", "-b", branch)
        for rel, text in files.items():
            self.put(rel, text)
        sha = self.commit(f"work on {branch}")
        self.git(self.root, "checkout", "-q", "main")
        return sha

    def worktree(self, name: str) -> Path:
        path = self.base / name
        self.git(self.root, "worktree", "add", "-q", "--detach", str(path), "main")
        return path

    def taken(self, contract: dict | None = None, **kw) -> tuple[dict, list]:
        kw.setdefault("origin_ref", ORIGIN_REF)
        return id_alloc.taken_ids(self.root, contract or self.contract, **kw)


class TakenIdsSources(GitRepo):
    def test_a_task_on_another_local_branch_is_taken(self):
        self.on_branch("side", {"company/tasks/side.md": task("TST-12")})
        self.assertFalse((self.root / "company/tasks/side.md").exists())
        ids, _ = self.taken()
        self.assertEqual(ids.get("TST-12"), {"company/tasks/side.md"})
        self.assertIn("TST-1", ids)

    def test_a_task_in_the_detached_head_of_another_worktree_is_taken(self):
        other = self.worktree("wt-detached")
        self.put("company/tasks/there.md", task("TST-15"), other)
        self.commit("detached work", other)
        self.assertEqual(self.git(self.root, "branch", "--contains", self.git(other, "rev-parse", "HEAD")), "")
        ids, _ = self.taken()
        self.assertIn("TST-15", ids)

    def test_a_task_of_an_entity_only_on_the_origin_is_taken(self):
        other = self.base / "other"
        self.git(self.base, "clone", "-q", str(self.origin), str(other))
        self.put("departments/NEW/tasks/far.md", task("TST-40"), other)
        self.commit("far", other)
        self.git(other, "push", "-q", "origin", "main")
        self.git(self.root, "fetch", "-q", "origin")
        self.assertFalse((self.root / "departments/NEW").exists())
        ids, _ = self.taken()
        self.assertEqual(ids.get("TST-40"), {"departments/NEW/tasks/far.md"})

    def test_a_file_outside_a_tasks_folder_holds_no_number(self):
        self.on_branch("side", {"tools/y.md": "---\nid: TST-501\n---\n"})
        self.put("tools/x.md", "---\nid: TST-500\n---\n")
        ids, _ = self.taken()
        self.assertNotIn("TST-500", ids)
        self.assertNotIn("TST-501", ids)

    def test_only_the_header_id_counts(self):
        self.on_branch("side", {"company/tasks/seven.md": task("TST-7") + "\nid: TST-900\n"})
        self.put("company/tasks/eight.md", task("TST-8") + "\n---\nid: TST-901\n---\n")
        ids, _ = self.taken()
        self.assertIn("TST-7", ids)
        self.assertIn("TST-8", ids)
        self.assertNotIn("TST-900", ids)
        self.assertNotIn("TST-901", ids)

    def test_a_file_whose_first_line_is_not_the_delimiter_holds_no_number(self):
        self.on_branch("side", {"company/tasks/late.md": "\n" + task("TST-60")})
        self.put("company/tasks/late-here.md", "# Title\n" + task("TST-61"))
        ids, _ = self.taken()
        self.assertNotIn("TST-60", ids)
        self.assertNotIn("TST-61", ids)

    def test_a_path_with_polish_letters_comes_back_unquoted(self):
        self.on_branch("side", {"projects/ŁÓDŹ/tasks/l.md": task("TST-50")})
        ids, _ = self.taken()
        self.assertEqual(ids.get("TST-50"), {"projects/ŁÓDŹ/tasks/l.md"})

    def test_a_tracked_task_under_a_hidden_folder_holds_no_number(self):
        self.on_branch("side", {".claude/worktrees/x/company/tasks/t.md": task("TST-70"),
                                "company/.hidden/tasks/u.md": task("TST-71")})
        self.put(".template/company/tasks/v.md", task("TST-72"))
        ids, _ = self.taken()
        for number in ("TST-70", "TST-71", "TST-72"):
            self.assertNotIn(number, ids)

    def test_an_excluded_prefix_holds_no_number(self):
        self.on_branch("side", {"vendor/tasks/v.md": task("TST-80")})
        self.put("vendor/tasks/w.md", task("TST-81"))
        ids, _ = self.taken(exclude=("vendor/",))
        self.assertNotIn("TST-80", ids)
        self.assertNotIn("TST-81", ids)
        ids, _ = self.taken()
        self.assertIn("TST-80", ids)
        self.assertIn("TST-81", ids)

    def test_the_archive_counts_and_a_generated_file_does_not(self):
        self.on_branch("side", {"company/tasks/_archive/old.md": task("TST-90"),
                                "company/tasks/_index.md": task("TST-91")})
        ids, _ = self.taken()
        self.assertIn("TST-90", ids)
        self.assertNotIn("TST-91", ids)

    def test_the_working_tree_counts_untracked_files_unless_the_caller_reads_it_itself(self):
        self.put("company/tasks/fresh.md", task("TST-30"))
        ids, _ = self.taken()
        self.assertEqual(ids.get("TST-30"), {"company/tasks/fresh.md"})
        ids, _ = self.taken(worktree=False)
        self.assertNotIn("TST-30", ids)

    def test_personal_git_settings_do_not_change_the_result(self):
        self.on_branch("side", {"company/tasks/side.md": task("TST-12"), "projects/ŁÓDŹ/tasks/l.md": task("TST-50")})
        expected = self.taken()
        import os  # noqa: PLC0415
        settings = {"grep.lineNumber": "true", "grep.column": "true", "grep.patternType": "fixed",
                    "color.grep": "always", "color.ui": "always", "grep.fullName": "true",
                    "core.quotePath": "true", "grep.extendedRegexp": "false"}
        env = {"GIT_CONFIG_COUNT": str(len(settings))}
        for n, (key, value) in enumerate(settings.items()):
            env[f"GIT_CONFIG_KEY_{n}"], env[f"GIT_CONFIG_VALUE_{n}"] = key, value
        with mock.patch.dict(os.environ, env):
            self.assertEqual(self.taken(), expected)
        self.assertIn("TST-12", expected[0])

    def test_line_endings_of_a_revision_and_of_the_disk_are_read_alike(self):
        crlf = task("TST-95").replace("\n", "\r\n")
        self.on_branch("side", {"company/tasks/crlf.md": crlf})
        self.put("company/tasks/crlf-here.md", task("TST-96").replace("\n", "\r\n"))
        ids, _ = self.taken()
        self.assertIn("TST-95", ids)
        self.assertIn("TST-96", ids)

    def test_the_same_state_gives_the_same_result(self):
        self.on_branch("side", {"company/tasks/side.md": task("TST-12")})
        other = self.worktree("wt-same")
        self.put("company/tasks/untracked.md", task("TST-20"), other)
        contract = dict(self.contract, id_allocation={"worktrees": True})
        self.assertEqual(self.taken(contract), self.taken(contract))
        self.assertEqual(self.taken(), self.taken())


class TakenIdsHeaderParity(GitRepo):
    """The number of a file on disk and of the same file in a revision come from one reading of the
    header, and it gives what task_header.header_id gives for every well-formed task — the shape of the
    number checked on top."""

    CASES = {
        "plain.md": "---\nid: TST-1\ntitle: x\n---\nbody\n",
        "quoted.md": "---\nid: \"TST-2\"\ntitle: x\n---\n",
        "single-quoted.md": "---\nid: 'TST-3'\n---\n",
        "two-ids.md": "---\nid: TST-4\nid: TST-5\n---\n",
        "dash-line.md": "---\ntitle: x\n---x\nid: TST-6\n---\n",
        "id-after-header.md": "---\ntitle: x\n---\nid: TST-7\n",
        "unterminated.md": "---\nid: TST-8\ntitle: x\n",
        "no-delimiter.md": "id: TST-9\n",
        "spaces-after-delimiter.md": "---  \nid: TST-10\n---   \n",
        "bad-shape.md": "---\nid: XYZ-11\n---\n",
        "crlf.md": "---\r\nid: TST-12\r\n---\r\n",
    }

    def test_disk_and_revision_read_what_header_id_reads(self):
        self.on_branch("side", {f"company/tasks/rev-{name}": text for name, text in self.CASES.items()})
        for name, text in self.CASES.items():
            self.put(f"company/tasks/{name}", text)
        ids, _ = self.taken()
        by_path = {path: number for number, paths in ids.items() for path in paths}
        rx = task_header.id_re("TST")
        for name, text in self.CASES.items():
            expected = task_header.header_id(text)
            expected = expected if expected and rx.match(expected) else None
            with self.subTest(name=name):
                self.assertEqual(by_path.get(f"company/tasks/{name}"), expected)
                self.assertEqual(by_path.get(f"company/tasks/rev-{name}"), expected)


class TakenIdsSwitches(GitRepo):
    def test_the_ceiling_reads_the_newest_revisions_and_names_the_rest(self):
        for n in range(1, 6):
            self.on_branch(f"b{n}", {f"company/tasks/b{n}.md": task(f"TST-10{n}")})
        with mock.patch.object(id_alloc, "REVISION_CEILING", 2):
            ids, warnings = self.taken()
        self.assertIn("TST-104", ids)
        self.assertIn("TST-105", ids)
        for n in (1, 2, 3):
            self.assertNotIn(f"TST-10{n}", ids)
        said = "\n".join(warnings)
        for n in (1, 2, 3):
            self.assertIn(f"`b{n}`", said)
        for n in (4, 5):
            self.assertNotIn(f"`b{n}`", said)
        self.assertIn("TST-1", ids, "HEAD and the origin's tip are outside the ceiling")

    def test_without_other_branches_head_and_the_origin_tip_stay(self):
        self.on_branch("side", {"company/tasks/side.md": task("TST-12")})
        other = self.base / "other"
        self.git(self.base, "clone", "-q", str(self.origin), str(other))
        self.put("departments/NEW/tasks/far.md", task("TST-40"), other)
        self.commit("far", other)
        self.git(other, "push", "-q", "origin", "main")
        self.git(self.root, "fetch", "-q", "origin")
        self.put("company/tasks/second.md", task("TST-2"))
        self.commit("second")
        (self.root / "company/tasks/second.md").unlink()
        contract = dict(self.contract, id_allocation={"branches": False})
        ids, _ = self.taken(contract, worktree=False)
        self.assertNotIn("TST-12", ids)
        self.assertIn("TST-40", ids)
        self.assertIn("TST-2", ids, "HEAD is read although the working tree lost the file")

    def test_without_other_branches_another_worktrees_head_is_not_read(self):
        other = self.worktree("wt-off")
        self.put("company/tasks/there.md", task("TST-15"), other)
        self.commit("detached work", other)
        ids, _ = self.taken(dict(self.contract, id_allocation={"branches": False}))
        self.assertNotIn("TST-15", ids)

    def test_worktree_files_on_disk_are_read_only_with_the_key(self):
        other = self.worktree("wt-files")
        self.put("company/tasks/untracked.md", task("TST-20"), other)
        self.put("company/tasks/_archive/untracked-old.md", task("TST-22"), other)
        ids, _ = self.taken()
        self.assertNotIn("TST-20", ids)
        ids, _ = self.taken(dict(self.contract, id_allocation={"worktrees": True}))
        self.assertIn("TST-20", ids)
        self.assertIn("TST-22", ids)
        ids, _ = self.taken(dict(self.contract, id_allocation={"branches": False, "worktrees": True}))
        self.assertIn("TST-20", ids)

    def test_a_task_folder_the_worktrees_head_does_not_know_is_not_read(self):
        other = self.worktree("wt-unknown")
        self.put("departments/ZZZ/tasks/new.md", task("TST-21"), other)
        ids, _ = self.taken(dict(self.contract, id_allocation={"worktrees": True}))
        self.assertNotIn("TST-21", ids)

    def test_a_worktree_gone_from_disk_is_named_and_the_rest_is_read(self):
        gone = self.worktree("wt-gone")
        kept = self.worktree("wt-kept")
        self.put("company/tasks/kept.md", task("TST-23"), kept)
        self.on_branch("side", {"company/tasks/side.md": task("TST-12")})
        rmtree(gone)
        ids, warnings = self.taken(dict(self.contract, id_allocation={"worktrees": True}))
        self.assertIn("TST-23", ids)
        self.assertIn("TST-12", ids)
        self.assertIn("TST-1", ids)
        self.assertTrue(any("wt-gone" in w for w in warnings), warnings)

    def test_worktrees_past_the_ceiling_are_named_and_the_newest_are_read(self):
        made = {}
        for n, name in enumerate(("wt-old", "wt-mid", "wt-new"), 1):
            made[name] = self.worktree(name)
            self.put("company/tasks/untracked.md", task(f"TST-3{n}"), made[name])
            index = Path(self.git(made[name], "rev-parse", "--git-path", "index").strip())
            index = index if index.is_absolute() else made[name] / index
            os.utime(index, (1_800_000_000 + n * 100, 1_800_000_000 + n * 100))
        contract = dict(self.contract, id_allocation={"worktrees": True})
        with mock.patch.object(id_alloc, "WORKTREE_CEILING", 2):
            ids, warnings = self.taken(contract)
        self.assertIn("TST-33", ids)
        self.assertIn("TST-32", ids)
        self.assertNotIn("TST-31", ids)
        said = "\n".join(warnings)
        self.assertIn("wt-old", said)
        self.assertNotIn("wt-mid", said)
        self.assertNotIn("wt-new", said)


class TakenIdsExtraRevisionsByCommits(GitRepo):
    """Other revisions are read through the commits the mandatory sources do not hold (D1): a task file
    a branch has not changed since it forked from the origin brings no number to a merge — the origin's
    version replaces it — so only files that commits outside HEAD and the origin's tip added or changed
    hold a number; a merge commit counts for the files it settled."""

    def push_main(self) -> None:
        self.git(self.root, "push", "-q", "origin", "main")
        self.git(self.root, "fetch", "-q", "origin")

    def run_git(self, *args: str, input: str | None = None) -> subprocess.CompletedProcess:
        import os  # noqa: PLC0415
        return subprocess.run(["git", *args], cwd=str(self.root), capture_output=True, text=True, encoding="utf-8",
                              errors="replace", input=input, env=dict(os.environ), **NO_WINDOW)

    def merged_in_a_conflict(self) -> None:
        """Branch `left` carries a merge of `right` whose task file was settled by hand to TST-77 —
        a number no other commit holds."""
        self.put("company/tasks/m.md", task("TST-70"))
        self.commit("m")
        self.push_main()
        self.on_branch("left", {"company/tasks/m.md": task("TST-71")})
        self.on_branch("right", {"company/tasks/m.md": task("TST-72")})
        self.git(self.root, "checkout", "-q", "left")
        self.assertNotEqual(self.run_git("merge", "-q", "--no-edit", "right").returncode, 0)
        self.put("company/tasks/m.md", task("TST-77"))
        self.commit("settled by hand")
        self.git(self.root, "checkout", "-q", "main")
        self.assertEqual(len(self.git(self.root, "show", "-s", "--format=%P", "left").split()), 2)

    def test_a_number_a_branch_keeps_unchanged_since_it_forked_is_not_taken_once_the_origin_renumbered_it(self):
        # Intended: merging the branch brings the origin's TST-51 into that file, never TST-50 back.
        self.put("company/tasks/fifty.md", task("TST-50"))
        self.commit("fifty")
        self.push_main()
        self.on_branch("side", {"company/tasks/sixty.md": task("TST-60")})
        self.put("company/tasks/fifty.md", task("TST-51"))
        self.commit("renumbered on main")
        self.push_main()
        self.assertIn("id: TST-50", self.git(self.root, "show", "side:company/tasks/fifty.md"))
        ids, _ = self.taken()
        self.assertEqual(ids.get("TST-60"), {"company/tasks/sixty.md"}, "the branch was read")
        self.assertNotIn("TST-50", ids)
        self.assertEqual(ids.get("TST-51"), {"company/tasks/fifty.md"})

    def test_a_task_file_settled_only_in_a_merge_on_a_branch_is_taken(self):
        self.merged_in_a_conflict()
        ids, _ = self.taken()
        self.assertEqual(ids.get("TST-77"), {"company/tasks/m.md"})

    def test_one_file_text_under_two_paths_gives_both_paths(self):
        self.on_branch("side", {"company/tasks/twin.md": task("TST-13"), "projects/P/tasks/twin.md": task("TST-13")})
        ids, _ = self.taken()
        self.assertEqual(ids.get("TST-13"), {"company/tasks/twin.md", "projects/P/tasks/twin.md"})

    def test_personal_log_settings_do_not_change_the_result(self):
        self.merged_in_a_conflict()
        self.git(self.root, "checkout", "-q", "--orphan", "lone")
        self.git(self.root, "rm", "-r", "-f", "-q", ".")
        self.put("company/tasks/lone.md", task("TST-88"))
        self.commit("a root commit of its own")
        self.git(self.root, "checkout", "-q", "main")
        expected = self.taken()
        self.assertIn("TST-77", expected[0])
        self.assertIn("TST-88", expected[0])
        import os  # noqa: PLC0415
        settings = {"log.diffMerges": "combined", "log.showRoot": "false", "diff.renames": "copies",
                    "core.abbrev": "7", "log.showSignature": "true", "color.ui": "always", "core.quotePath": "true",
                    "log.decorate": "full", "diff.noprefix": "true"}
        env = {"GIT_CONFIG_COUNT": str(len(settings))}
        for n, (key, value) in enumerate(settings.items()):
            env[f"GIT_CONFIG_KEY_{n}"], env[f"GIT_CONFIG_VALUE_{n}"] = key, value
        with mock.patch.dict(os.environ, env):
            self.assertEqual(self.taken(), expected)

    def test_a_branch_whose_history_cannot_be_walked_is_named_and_the_rest_is_read(self):
        # A history git cannot walk past a commit that parses is not made by hand here: git refuses
        # such a tip already when it is resolved (test_an_unreadable_extra_revision_is_named_...).
        self.on_branch("side", {"company/tasks/side.md": task("TST-12")})
        lost = self.on_branch("lost", {"company/tasks/lost.md": task("TST-14")})
        real = id_alloc._Reader._log_run

        def walk(reader, positives, negatives):
            if lost in positives:
                return id_alloc._Run(128, b"", "fatal: unable to read tree 3333")
            return real(reader, positives, negatives)

        with mock.patch.object(id_alloc._Reader, "_log_run", walk):
            ids, warnings = self.taken(strict=True)
        self.assertIn("TST-12", ids)
        self.assertIn("TST-1", ids)
        self.assertNotIn("TST-14", ids)
        self.assertTrue(any("`lost`" in w and "unable to read tree" in w for w in warnings), warnings)

    def test_a_walk_that_runs_out_of_time_is_not_done_again_and_is_named_once(self):
        for n in range(3):
            self.on_branch(f"b{n}", {f"company/tasks/b{n}.md": task(f"TST-2{n}")})
        calls = []

        def walk(reader, positives, negatives):
            calls.append(list(positives))
            return id_alloc._Run(-1, b"", "git log timed out after 60 s", True)

        with mock.patch.object(id_alloc._Reader, "_log_run", walk):
            ids, warnings = self.taken(strict=True)
        self.assertEqual(len(calls), 1, calls)
        self.assertIn("TST-1", ids)
        for n in range(3):
            self.assertNotIn(f"TST-2{n}", ids)
        said = [w for w in warnings if "timed out" in w]
        self.assertEqual(len(said), 1, warnings)
        for n in range(3):
            self.assertIn(f"`b{n}`", said[0])


class TakenIdsObstacles(GitRepo):
    def test_no_remote_is_a_warning_and_the_working_tree_and_head_are_read(self):
        self.git(self.root, "remote", "remove", "origin")
        self.put("company/tasks/second.md", task("TST-2"))
        self.commit("second")
        self.put("company/tasks/third.md", task("TST-3"))
        ids, warnings = self.taken()
        self.assertEqual(sorted(ids), ["TST-1", "TST-2", "TST-3"])
        self.assertTrue(any("origin" in w for w in warnings), warnings)

    def test_no_origin_tip_is_a_warning_even_in_strict(self):
        self.git(self.root, "update-ref", "-d", ORIGIN_REF)
        ids, warnings = self.taken(strict=True)
        self.assertIn("TST-1", ids)
        self.assertTrue(any("origin/main" in w for w in warnings), warnings)

    def test_no_git_is_a_warning_and_nothing_is_read(self):
        bare = self.base / "plain"
        bare.mkdir()
        (bare / "company/tasks").mkdir(parents=True)
        (bare / "company/tasks/a.md").write_text(task("TST-3"), encoding="utf-8")
        ids, warnings = id_alloc.taken_ids(bare, self.contract, origin_ref=ORIGIN_REF, worktree=False)
        self.assertEqual(ids, {})
        self.assertTrue(warnings)

    def test_a_folder_inside_a_repository_is_not_read_as_that_repository(self):
        inner = self.root / "company"
        ids, warnings = id_alloc.taken_ids(inner, self.contract, origin_ref=ORIGIN_REF, worktree=False)
        self.assertEqual(ids, {})
        self.assertTrue(warnings)

    def test_strict_raises_when_the_origin_tip_is_an_object_that_is_not_there(self):
        self.git(self.root, "pack-refs", "--all")
        (self.root / ".git" / "refs" / "remotes" / "origin").mkdir(parents=True, exist_ok=True)
        (self.root / ".git" / "refs" / "remotes" / "origin" / "main").write_text("1" * 40 + "\n", encoding="utf-8")
        with self.assertRaises(id_alloc.SourceUnreadable) as caught:
            self.taken(strict=True)
        self.assertIn("origin/main", str(caught.exception))
        ids, warnings = self.taken()
        self.assertIn("TST-1", ids)
        self.assertTrue(any("origin/main" in w for w in warnings), warnings)

    def test_an_unreadable_extra_revision_is_named_and_the_rest_is_read(self):
        self.on_branch("side", {"company/tasks/side.md": task("TST-12")})
        (self.root / ".git" / "refs" / "heads" / "broken").write_text("2" * 40 + "\n", encoding="utf-8")
        ids, warnings = self.taken(strict=True)
        self.assertIn("TST-12", ids)
        self.assertTrue(any("`broken`" in w for w in warnings), warnings)


class AllocationShape(unittest.TestCase):
    def test_two_logical_switches_and_nothing_else(self):
        self.assertEqual(task_header.contract_problems({"id_allocation": {"branches": True, "worktrees": False}}), [])
        self.assertEqual(task_header.contract_problems({"id_allocation": {}}), [])
        found = task_header.contract_problems({"id_allocation": {"branch": True}})
        self.assertEqual(len(found), 1, found)
        self.assertIn("`branch`", found[0])
        self.assertIn("`id_allocation`", found[0])
        for bad in ({"branches": "no"}, {"worktrees": 1}, [True], "branches"):
            with self.subTest(value=bad):
                found = task_header.contract_problems({"id_allocation": bad})
                self.assertTrue(found)
                self.assertIn("`id_allocation", found[0])


if __name__ == "__main__":
    unittest.main()
