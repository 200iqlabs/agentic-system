"""Tests for collect.py — run: tools/py -m unittest tools/rules/test_collect.py"""

import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from collect import collect, imports_of  # noqa: E402

STORE = """\
schema: rule-store/1
home: {home}
covering_role: unsettled
last_updated: 2026-09-28
{extra}rules:
  - id: {rid}-accepted
    content: Reguła przyjęta domu {home}.
    scope: wszędzie
    anti_scope: nigdzie
    exception_path: zapytaj
    source_signal:
      kind: decision
      source: test
    home: {home}
    state: accepted
    counter: 1
  - id: {rid}-odrzucona
    content: Reguła odrzucona domu {home}.
    scope: wszędzie
    anti_scope: nigdzie
    exception_path: zapytaj
    source_signal:
      kind: decision
      source: test
    home: {home}
    state: refused
    counter: 1
  - id: {rid}-wycofana
    content: Reguła wycofana domu {home}.
    scope: wszędzie
    anti_scope: nigdzie
    exception_path: zapytaj
    source_signal:
      kind: decision
      source: test
    home: {home}
    state: withdrawn
    counter: 3
    withdrawn_on: 2026-11-18
    replaced_by: []
    withdrawn_reason: Praktyka poszła inaczej.
"""

ARCHIVE = """\
schema: rule-archive/1
home: {home}
last_updated: 2026-11-21
rules:
  - id: archiwum-{home}
    content: Reguła z archiwum domu {home}.
    scope: wszędzie
    anti_scope: nigdzie
    exception_path: zapytaj
    source_signal:
      kind: decision
      source: test
    home: {home}
    state: refused
    counter: 2
"""


class CollectTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.write("CLAUDE.md", "@AGENTS.md\n")
        self.write("AGENTS.md", textwrap.dedent("""\
            # Main
            Mail: reports@example.com, inline `@nope.md` stays text.

            @core/AGENTS.md
            @company/RULES.md

            ```
            @core/fenced.md
            ```
            """))
        self.write("core/AGENTS.md", "core rules\n")
        self.write("core/fenced.md", "never imported\n")
        self.write("nope.md", "never imported\n")
        self.write("company/RULES.md", "company rules @../deep/a.md\n")
        # a chain of imports longer than four hops
        self.write("deep/a.md", "@b.md\n")
        self.write("deep/b.md", "@c.md\n")
        self.write("deep/c.md", "@d.md\n")
        self.write("deep/d.md", "@e.md\n")
        self.write("deep/e.md", "too deep\n")
        self.write("dept/AGENTS.md", "department rules\n")
        self.write("dept/sub/CLAUDE.md", "@../AGENTS.md\nsub rules\n")
        self.write("rules.yaml", STORE.format(home="foundation", rid="root", extra=""))
        self.write("company/rules.yaml", STORE.format(home="company", rid="company", extra=""))
        self.write("dept/rules.yaml", STORE.format(home="dept", rid="dept", extra=""))
        self.write("other/rules.yaml", STORE.format(home="other", rid="other", extra=""))
        self.write("dept/data/waiting.yaml", STORE.format(
            home="tworzenie", rid="wait", extra="target_home: >-\n  gdzieś indziej\n"))

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel: str, text: str) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def rels(self, files):
        return [p.relative_to(self.root).as_posix() for p, _ in files]

    def test_imports_skip_code_mail_and_missing(self):
        found = [p.relative_to(self.root).as_posix() for p in imports_of(self.root / "AGENTS.md")]
        self.assertEqual(found, ["core/AGENTS.md", "company/RULES.md"])

    def test_root_chain_in_order_each_file_once(self):
        files, applying, elsewhere = collect(self.root, self.root)
        self.assertEqual(self.rels(files)[:4], ["CLAUDE.md", "AGENTS.md", "core/AGENTS.md", "company/RULES.md"])
        self.assertEqual(len(self.rels(files)), len(set(self.rels(files))))
        self.assertEqual([s.home for s in applying], ["foundation", "company"])
        self.assertEqual([s.home for s in elsewhere], ["tworzenie"])

    def test_import_depth_stops_at_four_hops(self):
        files, _, _ = collect(self.root, self.root)
        names = self.rels(files)
        # CLAUDE.md → AGENTS.md → company/RULES.md → a → b: hop four is b.md
        self.assertIn("deep/b.md", names)
        self.assertNotIn("deep/c.md", names)

    def test_nested_directory_adds_its_rules_and_store(self):
        files, applying, _ = collect(self.root, self.root / "dept" / "sub" / "file.md")
        names = self.rels(files)
        self.assertLess(names.index("company/RULES.md"), names.index("dept/AGENTS.md"))
        self.assertLess(names.index("dept/AGENTS.md"), names.index("dept/sub/CLAUDE.md"))
        self.assertEqual(names.count("dept/AGENTS.md"), 1)
        self.assertEqual([s.home for s in applying], ["foundation", "company", "dept"])

    def test_print_shows_binding_rules_only(self):
        result = subprocess.run(
            [sys.executable, str(HERE / "collect.py"), "dept", "--print", "--root", str(self.root)],
            capture_output=True, text=True, encoding="utf-8", cwd=self.root, check=True,
        )
        self.assertIn("core rules", result.stdout)
        self.assertIn("department rules", result.stdout)
        self.assertIn("Reguła przyjęta domu dept.", result.stdout)
        self.assertIn("Reguła przyjęta domu company.", result.stdout, "the company store binds everywhere")
        self.assertNotIn("Reguła odrzucona", result.stdout)
        self.assertNotIn("Reguła wycofana", result.stdout, "a withdrawn rule binds nobody (D6464)")
        self.assertNotIn("Reguła przyjęta domu other.", result.stdout)

    def test_an_archive_beside_a_store_changes_nothing(self):
        # The archive binds nobody and is read by id only (example-department-7128): neither the stores
        # collect finds nor what it prints may change when one lies beside a store.
        def run():
            files, applying, elsewhere = collect(self.root, self.root / "dept" / "sub" / "file.md")
            printed = subprocess.run(
                [sys.executable, str(HERE / "collect.py"), "dept", "--print", "--root", str(self.root)],
                capture_output=True, text=True, encoding="utf-8", cwd=self.root, check=True,
            ).stdout
            return self.rels(files), [s.rel for s in applying], [s.rel for s in elsewhere], printed

        without = run()
        self.write("rules.archive.yaml", ARCHIVE.format(home="foundation"))
        self.write("dept/rules.archive.yaml", ARCHIVE.format(home="dept"))
        with_archive = run()
        self.assertEqual(with_archive, without)
        self.assertNotIn("Reguła z archiwum", with_archive[3])

    def test_outside_repository_exits_2(self):
        result = subprocess.run(
            [sys.executable, str(HERE / "collect.py"), "/", "--root", str(self.root)],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    unittest.main()
