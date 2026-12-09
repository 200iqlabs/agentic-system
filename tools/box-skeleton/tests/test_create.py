"""Tests for create.py — run with `tools/py -m unittest tools/box-skeleton/tests/test_create.py`.

Every test builds a small repository laid out like one just made from the template, makes it a git
repository, and runs the script copied into it with the whole skeleton beside it — the repository's
own `skeleton/`, never a hand-written copy, so the files the tests check are the files a new department
gets. The fixture carries only what the script reads: the layout module, the neutral task contract, linter config and example department the template ships.
The repository's own validators are then run against the fixture with `--root`.

A department is never created in the repository the tests live in. 
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
TOOL = HERE.parent
REPO_ROOT = TOOL.parents[1]
NEUTRAL = REPO_ROOT / "tools" / "_neutral"
SCRIPT_REL = Path("tools") / "box-skeleton" / "create.py"
COPIED = (Path("tools") / "tasks" / "layout.py", Path("placement.yaml"))
# Linter config sections about the repository's tooling, which the fixture does not carry.
LINT_DROPPED = ("external_checks", "link_graph", "tool_mentions", "rules_size")
DAY = (date.today() - timedelta(days=1)).isoformat()
DEPT = "departments/OPS"


def snapshot(root: Path) -> dict[str, bytes]:
    out = {}
    for p in sorted(root.rglob("*")):
        parts = p.relative_to(root).parts
        if ".git" in parts or "__pycache__" in parts:
            continue
        out[p.relative_to(root).as_posix() + ("/" if p.is_dir() else "")] = p.read_bytes() if p.is_file() else b""
    return out


class CreateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve() / "kb"
        # The script and the whole skeleton; the README is left out, its links lead to the skill, not in the fixture.
        shutil.copytree(TOOL, self.root / "tools" / "box-skeleton",
                        ignore=shutil.ignore_patterns("__pycache__", "tests", "README.md"))
        for rel in COPIED:
            self.copy(REPO_ROOT / rel, rel)
        self.copy(NEUTRAL / "tools" / "tasks" / "schema.yaml", "tools/tasks/schema.yaml")
        lint_cfg = yaml.safe_load((NEUTRAL / "tools" / "context-lint" / "config.yaml").read_text(encoding="utf-8"))
        for key in LINT_DROPPED:
            lint_cfg.pop(key, None)
        self.write("tools/context-lint/config.yaml", yaml.safe_dump(lint_cfg, allow_unicode=True))
        shutil.copytree(NEUTRAL / "departments", self.root / "departments", dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__"))
        self.write("context/tasks/_index.md", "# Tasks\n\n<!-- AUTO:START -->\n<!-- AUTO:END -->\n")
        # The main rules file every repository made from the template carries; a department's rules file links it.
        self.write("AGENTS.md", "# Rules\n\nThe rules of the repository.\n")
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True, capture_output=True)

    def tearDown(self):
        self.tmp.cleanup()

    # --- helpers --------------------------------------------------------------------------------

    def run_script(self, *args, name="OPS", prefix="ops", goal="Run the nightly operations", day=DAY):
        argv = [sys.executable, str(self.root / SCRIPT_REL), "--root", str(self.root), "--name", name]
        if prefix is not None:
            argv += ["--prefix", prefix]
        if goal is not None:
            argv += ["--goal", goal]
        if day:
            argv += ["--date", day]
        argv += list(args)
        return subprocess.run(argv, cwd=self.root, capture_output=True, text=True, encoding="utf-8")

    def tool(self, rel, *argv, root_flag=True):
        """One of the repository's own tools, run against the fixture."""
        cmd = [sys.executable, str(REPO_ROOT / rel), *argv]
        if root_flag:
            cmd += ["--root", str(self.root)]
        return subprocess.run(cmd, cwd=self.root, capture_output=True, text=True, encoding="utf-8")

    def copy(self, src, rel):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, path)

    def read(self, rel):
        return (self.root / rel).read_text(encoding="utf-8")

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def skeleton_paths(self):
        """The department paths the skeleton gives, `.tmpl` dropped — the files a run must write."""
        out = set()
        for p in (TOOL / "skeleton").rglob("*"):
            if not p.is_file() or "__pycache__" in p.parts:
                continue
            rel = p.relative_to(TOOL / "skeleton").as_posix()
            rel = rel[: -len(".tmpl")] if rel.endswith(".tmpl") else rel
            out.add(f"{DEPT}/{rel}")
        return out

    def assert_sections(self, dept=DEPT):
        """The section standard on every Markdown file of the department but `CLAUDE.md`, whose one line
        `@AGENTS.md` is a format the harness dictates (the root's own `CLAUDE.md` draws the same finding)."""
        files = [str(p) for p in sorted((self.root / dept).rglob("*.md")) if p.name != "CLAUDE.md"]
        self.assertTrue(files)
        sections = self.tool("tools/sections/sections.py", "check", *files, root_flag=False)
        self.assertEqual(sections.returncode, 0, sections.stdout + sections.stderr)

    def assert_failed_cleanly(self, result, before, *needles):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(before, snapshot(self.root), "a failed run wrote something")
        for needle in needles:
            self.assertIn(needle, result.stderr)

    # --- cases ----------------------------------------------------------------------------------

    def test_creates_a_department_the_tools_accept(self):
        res = self.run_script("--process", "intake", "--process", "follow-up")
        self.assertEqual(res.returncode, 0, res.stderr)
        printed = res.stdout.splitlines()
        files = self.skeleton_paths()
        self.assertEqual(set(printed) - {f"{DEPT}/onboarding/", "departments/_index.md"}, files)
        self.assertIn("departments/_index.md", printed)
        self.assertTrue((self.root / DEPT / "onboarding").is_dir())

        for rel in files:
            text = self.read(rel)
            self.assertNotRegex(text, r"\{\{[A-Za-z_#^/]+\}\}", rel)
        marker = yaml.safe_load(self.read(f"{DEPT}/box.yaml"))
        self.assertEqual(marker["name"], "OPS")
        self.assertEqual(marker["prefix"], "ops")
        self.assertEqual(marker["processes"], ["intake", "follow-up"])
        self.assertEqual(marker["ledger"], {"writers": [], "counted_failures": []})
        for absent in ("number_prefix", "collections", "uses"):
            self.assertNotIn(absent, marker, f"`{absent}` stays commented out — its default has its own home")
        rules = yaml.safe_load(self.read(f"{DEPT}/rules.yaml"))
        self.assertEqual((rules["home"], rules["covering_role"], rules["rules"]), ("OPS", "unsettled", []))
        self.assertEqual(self.read(f"{DEPT}/CLAUDE.md"), "@AGENTS.md\n")
        self.assertIn("Run the nightly operations", self.read(f"{DEPT}/department.md"))
        self.assertIn("`intake`, `follow-up`", self.read(f"{DEPT}/department.md"))
        self.assertIn("](../../AGENTS.md)", self.read(f"{DEPT}/AGENTS.md"))
        self.assertIn("<!-- AUTO:START -->\n<!-- AUTO:END -->", self.read(f"{DEPT}/status.md"))

        index = self.read("departments/_index.md")
        self.assertIn(f"| [OPS](OPS/status.md) | Active | {DAY} | Run the nightly operations |", index)
        self.assertIn(f"> **Last updated:** {DAY}", index)

        check = self.run_script("--check", prefix=None, goal=None, day=None)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)

        schema = str(self.root / "tools/tasks/schema.yaml")
        lay = self.tool("tools/tasks/layout.py", "--schema", schema)
        self.assertIn(f"{DEPT}  prefix=ops", lay.stdout, lay.stdout + lay.stderr)
        self.assertNotIn("[!]", lay.stdout)
        regen = self.tool("tools/tasks/regen.py", "--schema", schema)
        self.assertEqual(regen.returncode, 0, regen.stdout + regen.stderr)
        stores = self.tool("tools/rules/validate.py")
        self.assertEqual(stores.returncode, 0, stores.stdout + stores.stderr)
        placement = subprocess.run([sys.executable, str(REPO_ROOT / "tools/placement/placement.py"),
                                    "--root", str(self.root), "lint"],
                                   cwd=self.root, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(placement.returncode, 0, placement.stdout + placement.stderr)
        self.assertNotIn(DEPT, placement.stdout)
        ledger = self.tool("tools/events/box_ledger.py", "check")
        self.assertEqual(ledger.returncode, 0, ledger.stdout + ledger.stderr)
        self.assert_sections()
        lint = self.tool("tools/context-lint/lint.py", "--json",
                         "--config", str(self.root / "tools/context-lint/config.yaml"))
        report = json.loads(lint.stdout)
        mine = [f for f in report["findings"] if f["path"].startswith(DEPT)]
        self.assertEqual(mine, [], lint.stdout)
        self.assertEqual([f for f in report["findings"] if f["level"] == "ERROR"], [], lint.stdout)

    def test_a_hyphen_joins_the_words_of_a_name(self):
        """`SPRZEDAZ-ACME` (decision D826): the name carries the client's company, so its words are joined by `-`.
        The run and `--check` pass, and the tools that read entity names see the department."""
        name, dept = "SPRZEDAZ-ACME", "departments/SPRZEDAZ-ACME"
        res = self.run_script(name=name, prefix="acme", goal="Sprzedaż Acme")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn(f"{dept}/box.yaml", res.stdout.splitlines())
        marker = yaml.safe_load(self.read(f"{dept}/box.yaml"))
        self.assertEqual((marker["name"], marker["prefix"]), (name, "acme"))
        self.assertEqual(yaml.safe_load(self.read(f"{dept}/rules.yaml"))["home"], name)
        self.assertIn(f"| [{name}]({name}/status.md) | Active | {DAY} | Sprzedaż Acme |",
                      self.read("departments/_index.md"))
        check = self.run_script("--check", name=name, prefix=None, goal=None, day=None)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)

        schema = str(self.root / "tools/tasks/schema.yaml")
        lay = self.tool("tools/tasks/layout.py", "--schema", schema)
        self.assertIn(f"{dept}  prefix=acme", lay.stdout, lay.stdout + lay.stderr)
        regen = self.tool("tools/tasks/regen.py", "--schema", schema)
        self.assertEqual(regen.returncode, 0, regen.stdout + regen.stderr)
        stores = self.tool("tools/rules/validate.py")
        self.assertEqual(stores.returncode, 0, stores.stdout + stores.stderr)
        self.assert_sections(dept)
        lint = self.tool("tools/context-lint/lint.py", "--json",
                         "--config", str(self.root / "tools/context-lint/config.yaml"))
        report = json.loads(lint.stdout)
        self.assertEqual([f for f in report["findings"] if f["path"].startswith(dept)], [], lint.stdout)
        self.assertEqual([f for f in report["findings"] if f["level"] == "ERROR"], [], lint.stdout)

    def test_a_hyphen_stands_only_between_words(self):
        before = snapshot(self.root)
        # A leading `-` never reaches the pattern: the command line reads `-OPS` as an option.
        for name in ("OPS-", "OPS--NIGHT", "OPS-night", "OPS-_NIGHT"):
            with self.subTest(name=name):
                self.assert_failed_cleanly(self.run_script(name=name), before, f"invalid department name `{name}`",
                                           "joined by one `-`")

    def test_dry_run_writes_nothing(self):
        before = snapshot(self.root)
        res = self.run_script("--dry-run")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn(f"{DEPT}/box.yaml", res.stdout.splitlines())
        self.assertIn("+| [OPS](OPS/status.md) | Active |", res.stderr)
        self.assertEqual(before, snapshot(self.root))

    def test_existing_folder_is_refused(self):
        self.write(f"{DEPT}/notes.md", "# notes\n")
        before = snapshot(self.root)
        self.assert_failed_cleanly(self.run_script(), before, f"{DEPT} exists")

    def test_name_taken_as_scope_case_insensitively(self):
        before = snapshot(self.root)
        res = self.run_script(name="EXAMPLE_PROJECT")
        self.assert_failed_cleanly(res, before, "taken as a commit scope",
                                   "departments/EXAMPLE_DEPARTMENT/projects/EXAMPLE_PROJECT", "#24")

    def test_prefix_taken_by_another_department(self):
        before = snapshot(self.root)
        self.assert_failed_cleanly(self.run_script(prefix="example"), before,
                                   "prefix `example` is taken by the department departments/EXAMPLE_DEPARTMENT")
        self.assert_failed_cleanly(self.run_script(prefix="sa"), before, "the foundation's")

    def test_every_reason_is_reported_at_once(self):
        before = snapshot(self.root)
        res = self.run_script("--process", "Bad Process", name="ops", prefix="Ops", goal="  ", day="2026-02-30")
        self.assert_failed_cleanly(res, before, "invalid department name", "invalid prefix", "empty goal",
                                   "invalid process", "invalid date")

    def test_yaml_reserved_word_is_refused(self):
        before = snapshot(self.root)
        self.assert_failed_cleanly(self.run_script("--process", "yes"), before, "reads in YAML as `True`")

    def test_ghost_row_in_the_index_is_refused(self):
        index = self.read("departments/_index.md").rstrip("\n") + "\n| OPS | Active | 2026-01-01 | ghost |\n"
        self.write("departments/_index.md", index)
        before = snapshot(self.root)
        self.assert_failed_cleanly(self.run_script(), before, "already lists `OPS`")

    def test_template_drift_is_reported(self):
        self.write("tools/box-skeleton/skeleton/extra.md.tmpl", "# {{NAME}}\n\n{{SPONSOR}}\n")
        before = snapshot(self.root)
        self.assert_failed_cleanly(self.run_script(), before, "template drift", "{{SPONSOR}}")

    def test_unbalanced_block_is_reported(self):
        self.write("tools/box-skeleton/skeleton/extra.md.tmpl", "# {{NAME}}\n\n{{#PROCESSES}}\nx\n")
        before = snapshot(self.root)
        self.assert_failed_cleanly(self.run_script(), before, "template drift", "never closed")

    def test_check_names_a_missing_file(self):
        self.assertEqual(self.run_script().returncode, 0)
        (self.root / DEPT / "placement.yaml").unlink()
        check = self.run_script("--check", prefix=None, goal=None, day=None)
        self.assertEqual(check.returncode, 1, check.stdout + check.stderr)
        self.assertIn(f"{DEPT}/placement.yaml: missing", check.stdout)


if __name__ == "__main__":
    unittest.main()
