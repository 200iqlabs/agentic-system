"""Tests for autoload.py — run: tools/py -m unittest tools/rules/test_autoload.py

Each test builds a throwaway repository (git init, a root AGENTS.md importing two files, one
department with its own AGENTS.md) and runs the script there as a subprocess, the way the hook
and sync-skills run it. Nothing in the real repository is touched.
"""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
SCRIPT = HERE / "autoload.py"
LAYOUT = REPO / "tools" / "tasks" / "layout.py"

CURSOR = ".cursor/rules/regula-rdzen-i-czesc-firmowa.mdc"
COPILOT = ".github/instructions/regula-rdzen-i-czesc-firmowa.instructions.md"
COPILOT_DEPT = ".github/instructions/regula-dzialu-sales.instructions.md"
AG_CORE = ".agents/rules/regula-rdzen-szablonu.md"
AG_COMPANY = ".agents/rules/regula-czesc-firmowa.md"
CODEX = "AGENTS.override.md"
VSCODE = ".vscode/settings.json"
DEPT_CLAUDE = "departments/SALES/CLAUDE.md"

LIMITS = """\
checks:
  status_max_lines: 80
rules_size:
  limits:
    antigravity_rule_file:
      measure: bytes
      max: {ag}
    codex_chain:
      measure: chain_bytes
      max: {codex}
"""


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text), encoding="utf-8")


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8").stdout


class AutoloadTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        git(self.root, "init", "-q")
        write(self.root, "AGENTS.md", """\
            # Main rules

            @FOUNDATION.md
            @company/RULES.md

            Mail kontakt@firma.example is not an import.
            """)
        write(self.root, "CLAUDE.md", "@AGENTS.md\n")
        write(self.root, "FOUNDATION.md", "# Core\nCore rule.\n")
        write(self.root, "company/RULES.md", "# Company\nCompany rule.\n")
        write(self.root, "departments/SALES/box.yaml", "name: SALES\nprefix: sales\n")
        write(self.root, "departments/SALES/AGENTS.md", "# Sales rules\n")
        write(self.root, "departments/EMPTY/box.yaml", "name: EMPTY\n")
        write(self.root, "tools/tasks/schema.yaml", """\
            departments:
              roots: [departments]
              marker: box.yaml
              projects_dir: projects
            """)
        (self.root / "tools/tasks").mkdir(parents=True, exist_ok=True)   # the contract above made it
        shutil.copy(LAYOUT, self.root / "tools/tasks/layout.py")
        write(self.root, ".gitignore", "/AGENTS.override.md\n.vscode/\n")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def run_script(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root), *args],
                              capture_output=True, text=True, encoding="utf-8")

    def read(self, rel: str) -> str:
        return (self.root / rel).read_text(encoding="utf-8")

    def snapshot(self) -> dict[str, bytes]:
        return {str(p.relative_to(self.root)): p.read_bytes()
                for p in self.root.rglob("*")
                if p.is_file() and ".git" not in p.parts and "__pycache__" not in p.parts}

    def set_limits(self, ag: int, codex: int) -> None:
        write(self.root, "tools/context-lint/config.yaml", LIMITS.format(ag=ag, codex=codex))

    # --- the files ------------------------------------------------------------------------

    def test_without_limits_writes_cursor_copilot_and_department_file_only(self):
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for rel in (CURSOR, COPILOT, COPILOT_DEPT, DEPT_CLAUDE, VSCODE):
            self.assertTrue((self.root / rel).is_file(), rel)
        for rel in (AG_CORE, AG_COMPANY, CODEX):
            self.assertFalse((self.root / rel).exists(), rel)
        self.assertIn("progi nieustalone", result.stdout)
        self.assertFalse((self.root / "departments/EMPTY/CLAUDE.md").exists(),
                         "a department without AGENTS.md gets no CLAUDE.md")

    def test_every_composed_file_carries_the_header(self):
        self.set_limits(100_000, 100_000)
        self.run_script()
        for rel in (CURSOR, COPILOT, COPILOT_DEPT, DEPT_CLAUDE, AG_CORE, AG_COMPANY, CODEX):
            self.assertIn("Generowany przez tools/rules/autoload.py — nie edytuj", self.read(rel), rel)

    def test_references_follow_each_tool_syntax(self):
        self.set_limits(100_000, 100_000)
        self.run_script()
        cursor = self.read(CURSOR)
        self.assertIn("alwaysApply: true", cursor)
        self.assertIn("\n@FOUNDATION.md\n@company/RULES.md\n", cursor)
        copilot = self.read(COPILOT)
        self.assertIn('applyTo: "**"', copilot)
        self.assertIn("](../../FOUNDATION.md)", copilot)
        self.assertIn("](../../company/RULES.md)", copilot)
        self.assertNotIn("kontakt@firma.example", copilot)
        dept = self.read(COPILOT_DEPT)
        self.assertIn('applyTo: "departments/SALES/**"', dept)
        self.assertIn("](../../departments/SALES/AGENTS.md)", dept)
        self.assertIn("trigger: always_on", self.read(AG_CORE))
        self.assertIn("](../../FOUNDATION.md)", self.read(AG_CORE))
        self.assertTrue(self.read(DEPT_CLAUDE).endswith("\n@AGENTS.md\n"))
        self.assertEqual(json.loads(self.read(VSCODE)), {"chat.includeReferencedInstructions": True})

    def test_a_file_the_core_imports_reaches_every_tool(self):
        self.set_limits(100_000, 100_000)
        write(self.root, "FOUNDATION.md", "# Core\n\n@IDENTITY.md\n\nCore rule.\n")
        write(self.root, "IDENTITY.md", "# Identity\nWho you are.\n")
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("\n@FOUNDATION.md\n@IDENTITY.md\n@company/RULES.md\n",
                      self.read(CURSOR))
        self.assertIn("[Tożsamość agenta — IDENTITY.md](../../IDENTITY.md)",
                      self.read(COPILOT))
        self.assertIn("](../../IDENTITY.md)",
                      self.read(".agents/rules/regula-tozsamosc-agenta.md"))
        self.assertIn("Who you are.", self.read(CODEX))

    def test_hook_follows_an_import_of_an_imported_rules_file(self):
        # The core is a rules file by its name, so it is in the commit's snapshot before the
        # imports are followed — and still read for its own (a first version skipped it).
        self.set_limits(100_000, 100_000)
        write(self.root, "FOUNDATION.md", "# Core\n\n@IDENTITY.md\n\nCore rule.\n")
        write(self.root, "IDENTITY.md", "# Identity\nWho you are.\n")
        self.stage_sources()
        result = self.run_script("--hook")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("\n@FOUNDATION.md\n@IDENTITY.md\n@company/RULES.md\n",
                      self.staged(CURSOR))
        self.assertIn(".agents/rules/regula-tozsamosc-agenta.md", result.stdout.split())

    def test_codex_copy_holds_the_text_of_every_rules_file(self):
        self.set_limits(100_000, 100_000)
        self.run_script()
        codex = self.read(CODEX)
        for text in ("# Main rules", "Core rule.", "Company rule."):
            self.assertIn(text, codex)

    def test_codex_copy_leaves_out_a_withdrawn_rule_and_carries_its_successor(self):
        # A withdrawn rule binds nobody, so no tool's copy carries it.
        self.set_limits(100_000, 100_000)
        record = """\
              - id: {rid}
                content: {text}
                scope: wszędzie
                anti_scope: nigdzie
                exception_path: zapytaj
                source_signal:
                  kind: decision
                  source: test
                home: foundation
                state: {state}
                counter: 2
            """
        write(self.root, "rules.yaml", "schema: rule-store/1\nhome: foundation\ncovering_role: unsettled\n"
                                       "last_updated: 2026-11-18\nrules:\n"
              + textwrap.dedent(record.format(rid="stara", text="Wycofana reguła fundamentu.", state="withdrawn"))
              + "  withdrawn_on: 2026-11-18\n  replaced_by: [nowa]\n"
              + textwrap.dedent(record.format(rid="nowa", text="Następczyni reguły fundamentu.", state="accepted"))
              + "  replaces: [stara]\n")
        self.run_script()
        codex = self.read(CODEX)
        self.assertIn("Następczyni reguły fundamentu.", codex)
        self.assertNotIn("Wycofana reguła fundamentu.", codex)

    def test_an_archive_beside_a_store_changes_no_copy(self):
        # The archive binds nobody and is read by id only (example-department-7128), so no tool's copy
        # carries it and none changes when one lies beside a store.
        self.set_limits(100_000, 100_000)
        self.run_script()
        before = self.snapshot()
        write(self.root, "rules.archive.yaml", """\
            schema: rule-archive/1
            home: foundation
            last_updated: 2026-11-21
            rules:
              - id: z-archiwum
                content: Reguła fundamentu z archiwum.
                scope: wszędzie
                anti_scope: nigdzie
                exception_path: zapytaj
                source_signal:
                  kind: decision
                  source: test
                home: foundation
                state: refused
                counter: 2
            """)
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        after = self.snapshot()
        after.pop("rules.archive.yaml")
        self.assertEqual(after, before)
        self.assertNotIn("Reguła fundamentu z archiwum.", self.read(CODEX))
        self.assertEqual(self.run_script("--check").returncode, 0)

    def test_second_run_changes_nothing(self):
        self.set_limits(100_000, 100_000)
        self.run_script()
        before = self.snapshot()
        result = self.run_script()
        self.assertEqual(self.snapshot(), before)
        self.assertIn(" 0 zmienionych", result.stdout)
        self.assertEqual(self.run_script("--check").returncode, 0)

    # --- limits ---------------------------------------------------------------------------

    def test_over_the_limit_nothing_is_written_and_the_gap_is_named(self):
        self.set_limits(200, 60)
        result = self.run_script()
        self.assertFalse((self.root / AG_CORE).exists())
        self.assertFalse((self.root / CODEX).exists())
        self.assertIn("brakuje", result.stdout)
        self.assertIn("limit 200 B", result.stdout)

    def test_a_file_that_stops_fitting_is_removed(self):
        self.set_limits(100_000, 100_000)
        self.run_script()
        self.assertTrue((self.root / AG_COMPANY).is_file())
        write(self.root, "company/RULES.md", "# Company\n" + "x" * 5000 + "\n")
        self.set_limits(2000, 100_000)
        result = self.run_script()
        self.assertFalse((self.root / AG_COMPANY).exists())
        self.assertTrue((self.root / AG_CORE).is_file())
        self.assertIn("usunięty", result.stdout)

    def test_codex_copy_is_refused_when_git_would_track_it(self):
        self.set_limits(100_000, 100_000)
        write(self.root, ".gitignore", ".vscode/\n")
        result = self.run_script()
        self.assertFalse((self.root / CODEX).exists())
        self.assertIn("nie jest ignorowany przez gita", result.stdout)

    def test_limits_are_found_one_section_down(self):
        write(self.root, "tools/context-lint/config.yaml",
              "checks:\n" + textwrap.indent(LIMITS.format(ag=100_000, codex=100_000), "  "))
        self.run_script()
        self.assertTrue((self.root / AG_CORE).is_file())

    # --- ownership ------------------------------------------------------------------------

    def test_a_removed_import_takes_its_files_but_leaves_hand_written_ones(self):
        self.set_limits(100_000, 100_000)
        self.run_script()
        write(self.root, ".agents/rules/moja-regula.md", "---\ntrigger: always_on\n---\nmine\n")
        write(self.root, "AGENTS.md", "# Main rules\n\n@FOUNDATION.md\n")
        self.run_script()
        self.assertFalse((self.root / AG_COMPANY).exists())
        self.assertTrue((self.root / ".agents/rules/moja-regula.md").is_file())
        self.assertNotIn("company/RULES.md", self.read(CURSOR))

    def test_hand_written_file_in_the_way_is_a_conflict_and_is_kept(self):
        write(self.root, DEPT_CLAUDE, "@AGENTS.md\n\nA rule only Claude Code would see.\n")
        write(self.root, CURSOR, "---\nalwaysApply: true\n---\nmine\n")
        result = self.run_script()
        self.assertEqual(result.returncode, 1)
        self.assertIn("A rule only Claude Code would see.", self.read(DEPT_CLAUDE))
        self.assertEqual(self.read(CURSOR), "---\nalwaysApply: true\n---\nmine\n")
        self.assertIn("konflikt", result.stdout)

    def test_existing_department_file_with_the_import_alone_is_left_as_is(self):
        write(self.root, DEPT_CLAUDE, "@AGENTS.md\n")
        result = self.run_script()
        self.assertEqual(result.returncode, 0)
        self.assertEqual(self.read(DEPT_CLAUDE), "@AGENTS.md\n")

    def test_vscode_settings_keep_other_keys_and_skip_files_with_comments(self):
        write(self.root, VSCODE, '{\n  "editor.tabSize": 2\n}\n')
        self.run_script()
        self.assertEqual(json.loads(self.read(VSCODE)),
                         {"editor.tabSize": 2, "chat.includeReferencedInstructions": True})
        write(self.root, VSCODE, '{\n  // mine\n  "editor.tabSize": 2\n}\n')
        result = self.run_script()
        self.assertEqual(result.returncode, 1)
        self.assertIn("// mine", self.read(VSCODE))
        write(self.root, VSCODE, '{\n  // mine\n  "chat.includeReferencedInstructions": true\n}\n')
        self.assertEqual(self.run_script().returncode, 0)

    # --- modes ----------------------------------------------------------------------------

    def test_check_writes_nothing_and_reports_pending_work(self):
        before = self.snapshot()
        result = self.run_script("--check")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(self.snapshot(), before)
        self.assertIn("brakuje", result.stdout)

    def stage_sources(self) -> None:
        """Stage every source, as a commit of the whole setup would hold them."""
        # the core and the identity lie at the root since the foundation moved out of the template
        paths = [p for p in ("AGENTS.md", "CLAUDE.md", "FOUNDATION.md", "IDENTITY.md", "company", "departments", "tools")
                 if (self.root / p).exists()]
        git(self.root, "add", *paths)

    def staged(self, rel: str) -> str:
        return git(self.root, "show", f":{rel}")

    def test_hook_touches_git_files_only_when_a_source_is_staged(self):
        self.set_limits(100_000, 100_000)
        write(self.root, "notes.md", "unrelated\n")
        git(self.root, "add", "notes.md")
        result = self.run_script("--hook")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertFalse((self.root / CURSOR).exists())
        self.assertTrue((self.root / CODEX).is_file(), "local files are refreshed on every commit")

        self.stage_sources()
        result = self.run_script("--hook")
        staged = set(result.stdout.split())
        self.assertIn(CURSOR, staged)
        self.assertIn(DEPT_CLAUDE, staged)
        self.assertNotIn(CODEX, staged, "a local file is never printed for staging")
        self.assertNotIn(VSCODE, staged)
        # The script stages them itself — the hook adds nothing from the disk.
        in_index = set(git(self.root, "diff", "--cached", "--name-only").split())
        self.assertLessEqual(staged, in_index)
        self.assertEqual(self.staged(CURSOR), self.read(CURSOR))

    def test_hook_composes_what_the_commit_holds_not_the_disk(self):
        # LABS-738: another session adds an import to the company part and does not stage it;
        # this commit stages only the root rules file. Its Cursor rule must not reference the
        # file the commit does not hold.
        self.set_limits(100_000, 100_000)
        self.stage_sources()
        self.run_script("--hook")
        git(self.root, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
            "commit", "-qm", "init", "--no-verify")
        write(self.root, "company/extra.md", "# Extra\n")
        write(self.root, "company/RULES.md", "# Company\nCompany rule.\n@extra.md\n")
        write(self.root, "AGENTS.md", self.read("AGENTS.md") + "\nOne more sentence.\n")
        git(self.root, "add", "AGENTS.md")
        result = self.run_script("--hook")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("company/extra.md", self.staged(CURSOR))
        self.assertNotIn("company/extra.md", self.staged(COPILOT))
        self.assertNotIn(".agents/rules/regula-company-extra-md.md", result.stdout.split())
        self.assertEqual(git(self.root, "ls-files", "--", ".agents/rules/regula-company-extra-md.md"), "")
        # The working tree's copies show the whole picture, work in progress included.
        self.assertIn("@company/extra.md", self.read(CURSOR))

    def test_hook_gives_no_file_to_a_department_the_commit_does_not_hold(self):
        self.stage_sources()
        self.run_script("--hook")
        git(self.root, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
            "commit", "-qm", "init", "--no-verify")
        write(self.root, "departments/OPS/box.yaml", "name: OPS\n")
        write(self.root, "departments/OPS/AGENTS.md", "# Ops rules\n")
        write(self.root, "AGENTS.md", self.read("AGENTS.md") + "\nOne more sentence.\n")
        git(self.root, "add", "AGENTS.md")
        result = self.run_script("--hook")
        self.assertEqual(result.returncode, 0, result.stderr)
        ops = ".github/instructions/regula-dzialu-ops.instructions.md"
        self.assertNotIn(ops, result.stdout.split())
        self.assertEqual(git(self.root, "ls-files", "--", ops, "departments/OPS/CLAUDE.md"), "")
        self.assertTrue((self.root / ops).is_file(), "the working tree's copy is composed for the eye")

    def test_hook_takes_a_removed_file_out_of_the_commit(self):
        self.set_limits(100_000, 100_000)
        self.stage_sources()
        self.run_script("--hook")
        git(self.root, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
            "commit", "-qm", "init", "--no-verify")
        self.assertNotEqual(git(self.root, "ls-files", "--", AG_COMPANY), "")
        write(self.root, "AGENTS.md", "# Main rules\n\n@FOUNDATION.md\n")
        git(self.root, "add", "AGENTS.md")
        result = self.run_script("--hook")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(AG_COMPANY, result.stdout.split())
        self.assertEqual(git(self.root, "ls-files", "--", AG_COMPANY), "")
        self.assertFalse((self.root / AG_COMPANY).exists())

    def test_hook_recomposes_codex_copy_when_the_company_store_is_newer(self):
        # The company store binds in every session like the root one, so the copy for Codex
        # carries its rules and is stale once the store changes (the company layer).
        self.set_limits(100_000, 100_000)
        self.run_script()
        write(self.root, "company/rules.yaml", """\
            schema: rule-store/1
            home: company
            covering_role: unsettled
            last_updated: 2026-10-06
            rules:
              - id: regula-firmy
                content: Reguła Firmy w każdej rozmowie.
                scope: wszędzie
                anti_scope: nigdzie
                exception_path: zapytaj
                source_signal:
                  kind: decision
                  source: test
                home: company
                state: accepted
                counter: 1
            """)
        now = (self.root / "company/rules.yaml").stat().st_mtime
        for rel in ("AGENTS.md", "CLAUDE.md", "FOUNDATION.md", "company/RULES.md"):
            os.utime(self.root / rel, (now - 100, now - 100))
        os.utime(self.root / CODEX, (now - 10, now - 10))
        result = self.run_script("--hook")
        self.assertEqual(result.returncode, 0)
        self.assertIn("Reguła Firmy w każdej rozmowie.", self.read(CODEX))

    def test_hook_never_fails(self):
        write(self.root, "tools/tasks/schema.yaml", "departments: [unclosed\n")
        git(self.root, "add", "AGENTS.md")
        result = self.run_script("--hook")
        self.assertEqual(result.returncode, 0)

    # --- output encoding --------------------------------------------------------------------

    def run_in_legacy_code_page(self, *args: str) -> subprocess.CompletedProcess:
        """Start the script the way a bare `python` into a pipe does on Windows: streams in
        the locale code page, without the UTF-8 mode tools/py sets."""
        env = {**os.environ, "PYTHONUTF8": "0", "PYTHONIOENCODING": "cp1250"}
        return subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root), *args],
                              capture_output=True, env=env)

    def test_report_survives_a_stdout_in_a_legacy_code_page(self):
        result = self.run_in_legacy_code_page()
        errors = result.stderr.decode("utf-8", "replace")
        self.assertEqual(result.returncode, 0, errors)
        self.assertNotIn("Traceback", errors)
        self.assertIn("＋", result.stdout.decode("utf-8"))

    def test_hook_messages_stay_readable_on_a_stderr_in_a_legacy_code_page(self):
        self.stage_sources()
        result = self.run_in_legacy_code_page("--hook")
        self.assertIn("＋", result.stderr.decode("utf-8", "replace"))
        self.assertIn(CURSOR, result.stdout.decode("utf-8").split())


class ReadableOutputTest(unittest.TestCase):
    def test_a_stream_already_in_utf8_keeps_undecodable_path_bytes(self):
        # Under tools/py's UTF-8 mode stdout escapes bytes that are not UTF-8, so a path the
        # hook prints for `git add` comes back byte for byte; replacing them would stage nothing.
        sys.path.insert(0, str(HERE))
        import autoload

        raw = io.BytesIO()
        stream = io.TextIOWrapper(raw, encoding="utf-8", errors="surrogateescape")
        with mock.patch.object(sys, "stdout", stream), mock.patch.object(sys, "stderr", stream):
            autoload.readable_output()
        stream.write("departments/D\udcff/CLAUDE.md")
        stream.flush()
        self.assertEqual(raw.getvalue(), b"departments/D\xff/CLAUDE.md")


if __name__ == "__main__":
    unittest.main()
