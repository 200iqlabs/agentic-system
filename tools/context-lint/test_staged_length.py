"""Tests for the length gate of a commit — tools/context-lint/staged_length.py, block 25 of tools/hooks/pre-commit
. Run with `tools/py -m unittest tools/context-lint/test_staged_length.py`.

Each test builds a throwaway repository with the real catalog tool and layout module in it — the two the gate asks
which files owe a description and which boards count — and a linter configuration of its own; commits a baseline,
writes the inventory of old overruns of that baseline and commits it with the settings; then stages a change and
runs the script the way the hook does, in a process of its own. What is checked is the verdict: which texts halt
the commit and which pass. The limits and the inventory themselves are test_text_length.py's.
"""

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
REPO = HERE.parents[1]
SCRIPT = HERE / "staged_length.py"
sys.path.insert(0, str(HERE))
import staged_length as S  # noqa: E402
import text_length as T  # noqa: E402
from test_text_length import two_drives  # noqa: E402

CONFIG_REL = "tools/context-lint/config.yaml"
SETTINGS_REL = "tools/context-lint/text_length.yaml"
LONG_DESC = "Opis pliku, który mówi za dużo naraz: " + "szczegół za szczegółem, " * 9            # > 200
LONG_DESC_2 = "Inny opis pliku, też za długi jak na katalog: " + "jeszcze jedno zdanie, " * 9   # > 200
LONG_TASK = "Tytuł zadania, który z pewnością nie mieści się w osiemdziesięciu znakach limitu standardu"    # > 80
LONG_DECISION = ("Tytuł decyzji, który opowiada całe uzasadnienie zamiast nazwać w jednym zdaniu to, "
                 "co postanowiono, i dlatego nie mieści się w limicie")                                  # > 100
OLD_ROW = "Stary wiersz zamknięty, dłuższy niż limit — " + "o" * 280
NEW_ROW = "Nowy wiersz zamknięty, dłuższy niż limit — " + "n" * 280

CONFIG = textwrap.dedent(f"""\
    task_registry:
      schema: tools/tasks/schema.yaml
    text_length: {SETTINGS_REL}
    generated_regions: [AUTO, AUTO-BLOCK]
    catalog_exclude_dirs: [output, archive]
    self_index_marker: _index.md
    structural_files: [status.md, status_archive.md, catalog.md]
    scan_roots: []
    """)


def settings_yaml(variant: str, baseline: str) -> str:
    return textwrap.dedent(f"""\
        variant: {variant}
        baseline_commit: {baseline}
        limits: {{commit_title: 100, commit_title_max: 200, decision_title: 100, task_title: 80, file_description: 200, status_closed_row: 300}}
        commit_title_guard: 60
        """)


def header(**fields) -> str:
    return "---\n" + "".join(f'{k}: "{v}"\n' for k, v in fields.items()) + "---\n\n# Treść\n\ntekst\n"


def board(*rows: str, block: str = "") -> str:
    region = f"<!-- AUTO-BLOCK:START -->\n| Stan | Co |\n|---|---|\n{block}<!-- AUTO-BLOCK:END -->\n" if block else ""
    return "# Stan\n\n| Stan | Co |\n|---|---|\n" + "".join(f"| 🟢 | {r} |\n" for r in rows) + "\n" + region


@unittest.skipIf(shutil.which("git") is None, "the gate reads a git index")
class StagedLength(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve() / "repo"
        catalog = self.root / "tools/catalog"
        catalog.mkdir(parents=True)
        for path in (REPO / "tools/catalog").iterdir():
            if path.suffix == ".py" and not path.name.startswith("test_") or path.name == "config.yaml":
                shutil.copy2(path, catalog / path.name)
        (self.root / "tools/tasks").mkdir(parents=True)
        for name in ("layout.py", "schema.yaml"):
            shutil.copy2(REPO / "tools/tasks" / name, self.root / "tools/tasks" / name)
        self.write(CONFIG_REL, CONFIG)
        self.write("departments/D/box.yaml", "name: D\n")
        self.write("departments/D/catalog.md", "---\ndescription: \"Mapa działu D.\"\n---\n\n# D\n")
        self.write("departments/D/status.md", board(OLD_ROW, "krótki wiersz"))
        self.write("departments/D/data/old.md", header(description=LONG_DESC))
        self.write("departments/D/data/short.md", header(description="Krótki opis."))
        self.write("departments/D/tasks/old-task.md", header(id="D-1", title=LONG_TASK))
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "baseline")
        self.baseline = self.git("rev-parse", "HEAD").stdout.strip()
        self.inventory({("departments/D/data/old.md", T.FILE_DESCRIPTION, LONG_DESC),
                        ("departments/D/tasks/old-task.md", T.TASK_TITLE, LONG_TASK),
                        ("departments/D/status.md", T.CLOSED_ROW, f"| 🟢 | {OLD_ROW} |")})
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "the length standard and its inventory")

    # --- the repository -------------------------------------------------------------------

    def write(self, rel: str, text: str) -> None:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")

    def env(self) -> dict:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env["GIT_CONFIG_GLOBAL"] = os.devnull
        return env

    def git(self, *args: str) -> subprocess.CompletedProcess:
        proc = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                               "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false", *args],
                              cwd=self.root, capture_output=True, text=True, encoding="utf-8", env=self.env())
        self.assertEqual(proc.returncode, 0, f"git {' '.join(args)}: {proc.stderr}")
        return proc

    def stage(self, rel: str, text: str) -> None:
        self.write(rel, text)
        self.git("add", "--", rel)

    def inventory(self, texts, variant: str = "a") -> None:
        """The settings with this baseline, and beside them the inventory `old-texts generate` would write."""
        self.write(SETTINGS_REL, settings_yaml(variant, self.baseline))
        settings = T.load_settings(str(self.root / SETTINGS_REL))
        self.write("tools/context-lint/" + T.OLD_TEXTS_FILE,
                   T.render_old_texts({(p, k, T.digest(v)) for p, k, v in texts}, settings))

    def gate(self) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root), "--config", CONFIG_REL],
                              cwd=self.root, capture_output=True, text=True, encoding="utf-8", env=self.env())

    def assertHalts(self, proc, *paths):
        self.assertEqual(proc.returncode, 1, proc.stderr)
        named = [line.split(" — ", 1)[0].strip() for line in proc.stderr.splitlines() if line.startswith("  ")]
        self.assertEqual(named, sorted(paths), proc.stderr)
        self.assertIn("git add i commit jeszcze raz", proc.stderr)

    def assertPasses(self, proc):
        self.assertEqual((proc.returncode, proc.stderr), (0, ""))

    # --- descriptions ---------------------------------------------------------------------

    def test_a_new_description_over_its_limit_halts_and_says_what_to_do(self):
        self.stage("departments/D/data/new.md", header(description=LONG_DESC_2))
        proc = self.gate()
        self.assertHalts(proc, "departments/D/data/new.md")
        self.assertIn(f"opis pliku: {S.characters(len(LONG_DESC_2))}, limit 200 — „Inny opis pliku", proc.stderr)
        self.assertIn("szczegół przenieś do treści pliku albo do pliku w data/", proc.stderr)

    def test_an_old_description_in_a_file_edited_elsewhere_passes(self):
        self.stage("departments/D/data/old.md", header(description=LONG_DESC) + "\nnowy akapit\n")
        self.assertPasses(self.gate())

    def test_an_old_description_edited_and_still_over_its_limit_halts(self):
        self.stage("departments/D/data/old.md", header(description=LONG_DESC + " I jeszcze trochę."))
        self.assertHalts(self.gate(), "departments/D/data/old.md")

    def test_a_description_the_inventory_lists_passes_where_head_has_no_such_file(self):
        self.git("rm", "-q", "departments/D/data/old.md")
        self.git("commit", "-q", "-m", "removed")
        self.stage("departments/D/data/old.md", header(description=LONG_DESC))
        self.assertPasses(self.gate())
        # The inventory as the commit holds it decides: without its line the same text is new.
        self.inventory(set())
        self.git("add", "-A")
        self.assertHalts(self.gate(), "departments/D/data/old.md")

    def test_a_description_outside_the_catalogs_scope_passes(self):
        self.stage("departments/D/output/sealed.md", header(description=LONG_DESC_2))
        self.stage("notes.md", header(description=LONG_DESC_2))
        self.stage("departments/D/data/_index.md", header(description=LONG_DESC_2))
        self.assertPasses(self.gate())

    def test_an_error_already_on_the_branch_halts_no_commit_that_leaves_it_as_it_is(self):
        """Main of 12.11.2026: descriptions over the limit committed past the inventory. A commit that leaves the
        text as it is — of another file, or of the same file's body — is not the one to halt."""
        self.stage("departments/D/data/late.md", header(description=LONG_DESC_2))
        self.git("commit", "-q", "-m", "a long description slipped through")
        self.stage("departments/D/data/short.md", header(description="Krótki opis, poprawiony."))
        self.assertPasses(self.gate())
        self.stage("departments/D/data/late.md", header(description=LONG_DESC_2) + "\ndopisek\n")
        self.assertPasses(self.gate())

    # --- titles ---------------------------------------------------------------------------

    def test_new_task_and_decision_titles_halt_and_an_archived_task_passes(self):
        self.stage("departments/D/tasks/new-task.md", header(id="D-2", title=LONG_TASK + " (nowe)"))
        self.stage("departments/D/decisions/new-decision.md", header(title=LONG_DECISION))
        self.stage("departments/D/tasks/_archive/closed.md", header(id="D-3", title=LONG_TASK + " (stare)"))
        proc = self.gate()
        self.assertHalts(proc, "departments/D/decisions/new-decision.md", "departments/D/tasks/new-task.md")
        self.assertIn("tytuł zadania:", proc.stderr)
        self.assertIn("tytuł decyzji:", proc.stderr)

    def test_an_old_task_title_in_an_edited_task_passes(self):
        self.stage("departments/D/tasks/old-task.md", header(id="D-1", title=LONG_TASK) + "\npostęp\n")
        self.assertPasses(self.gate())

    # --- closed rows of a board ----------------------------------------------------------------

    def test_a_new_closed_row_over_its_limit_halts_and_the_old_one_passes(self):
        self.stage("departments/D/status.md", board(OLD_ROW, "krótki wiersz", "drugi krótki"))
        self.assertPasses(self.gate())
        self.stage("departments/D/status.md", board(OLD_ROW, NEW_ROW, "krótki wiersz"))
        proc = self.gate()
        self.assertHalts(proc, "departments/D/status.md")
        self.assertIn("zamknięty wiersz tablicy:", proc.stderr)
        self.assertIn("„| 🟢 | Nowy wiersz", proc.stderr)
        self.assertNotIn("Stary wiersz", proc.stderr)

    def test_a_row_in_a_generated_region_and_a_board_outside_every_entity_pass(self):
        self.stage("departments/D/status.md", board(OLD_ROW, "krótki wiersz", block=f"| 🟢 | {NEW_ROW} |\n"))
        self.stage("tools/_neutral/departments/X/status.md", board(NEW_ROW))
        self.stage("departments/D/.hidden/status.md", board(NEW_ROW))
        self.assertPasses(self.gate())

    # --- renames and merges ---------------------------------------------------------------

    def test_a_moved_file_keeps_its_text_and_passes_and_one_moved_and_rewritten_halts(self):
        self.stage("departments/D/data/moved.md", header(description=LONG_DESC_2) + "\n" + "treść " * 200 + "\n")
        self.git("commit", "-q", "-m", "written after the inventory")
        (self.root / "departments/D/data/sub").mkdir()
        self.git("mv", "departments/D/data/moved.md", "departments/D/data/sub/moved.md")
        self.assertPasses(self.gate())
        self.stage("departments/D/data/sub/moved.md",
                   header(description=LONG_DESC_2 + " Zmienione.") + "\n" + "treść " * 200 + "\n")
        self.assertHalts(self.gate(), "departments/D/data/sub/moved.md")

    def test_a_merge_passes_what_the_other_side_brings_and_halts_what_the_merge_writes(self):
        main = self.git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        self.git("checkout", "-q", "-b", "theirs")
        self.stage("departments/D/data/theirs.md", header(description=LONG_DESC_2))
        self.stage("departments/D/status.md", board(OLD_ROW, NEW_ROW, "krótki wiersz"))
        self.git("commit", "-q", "-m", "their work")
        self.git("checkout", "-q", main)
        self.stage("departments/D/data/ours.md", header(description="Nasz krótki opis."))
        self.git("commit", "-q", "-m", "our work")
        self.git("merge", "-q", "--no-ff", "--no-commit", "theirs")
        self.assertTrue((self.root / ".git/MERGE_HEAD").exists())
        self.assertPasses(self.gate())
        self.stage("departments/D/data/resolved.md", header(description=LONG_DESC + " (przy scalaniu)"))
        self.assertHalts(self.gate(), "departments/D/data/resolved.md")

    # --- the settings -----------------------------------------------------------------------

    def test_under_the_variant_report_a_new_text_is_a_warning_and_nothing_halts(self):
        self.write(SETTINGS_REL, settings_yaml("report", self.baseline))
        self.git("add", SETTINGS_REL)
        self.stage("departments/D/data/new.md", header(description=LONG_DESC_2))
        proc = self.gate()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("⚠ Za długi tekst w tym commicie", proc.stderr)
        self.assertIn("Wariant `report` standardu nie zatrzymuje commita", proc.stderr)

    def test_the_settings_are_read_as_the_commit_holds_them(self):
        """Another session's uncommitted switch to `report` on the disk does not let this commit through."""
        self.write(SETTINGS_REL, settings_yaml("report", self.baseline))
        self.stage("departments/D/data/new.md", header(description=LONG_DESC_2))
        self.assertHalts(self.gate(), "departments/D/data/new.md")

    def test_a_temporary_folder_on_another_drive_than_the_repository_still_judges(self):
        """The gate puts the settings and the inventory into the temporary folder — on Windows C: while the
        repository may lie on D:, where no relative path joins them. On a Windows station the gate fell over on every
        commit there and the hook let it through unjudged (18.11.2026). Run in this process to fake the drives."""
        self.stage("departments/D/data/new.md", header(description=LONG_DESC_2))
        with mock.patch.dict(os.environ, self.env(), clear=True), \
                mock.patch.object(os.path, "relpath", two_drives(str(self.root))):
            verdict, _ = S.check(str(self.root), CONFIG_REL)
        self.assertEqual(([t.path for t in verdict.texts], verdict.halts, verdict.inventory_error),
                         (["departments/D/data/new.md"], True, None))

    def test_a_configuration_without_the_standard_checks_nothing(self):
        self.write(CONFIG_REL, "scan_roots: []\n")
        self.git("add", CONFIG_REL)
        self.stage("departments/D/data/new.md", header(description=LONG_DESC_2))
        self.assertPasses(self.gate())

    def test_settings_that_do_not_load_judge_nothing_and_say_so(self):
        self.write(SETTINGS_REL, "variant: off\n")
        self.git("add", SETTINGS_REL)
        self.stage("departments/D/data/new.md", header(description=LONG_DESC_2))
        proc = self.gate()
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertIn("staged_length: ustawienia standardu długości", proc.stderr)

    def test_a_commit_with_nothing_of_the_standard_passes_in_silence(self):
        self.stage("tools/script.py", "print('x')\n")
        self.git("rm", "-q", "departments/D/data/short.md")
        self.assertPasses(self.gate())

    def test_on_an_unborn_branch_every_text_is_new_but_what_the_inventory_lists(self):
        other = Path(self.tmp.name).resolve() / "fresh"
        shutil.copytree(self.root, other, ignore=shutil.ignore_patterns(".git"))
        self.root = other
        self.git("init", "-q")
        self.write("departments/D/data/new.md", header(description=LONG_DESC_2))
        self.git("add", "-A")
        self.assertHalts(self.gate(), "departments/D/data/new.md")


class Words(unittest.TestCase):
    def test_the_number_of_characters_takes_its_polish_form(self):
        self.assertEqual([S.characters(n) for n in (1, 2, 5, 12, 22, 101, 372)],
                         ["1 znak", "2 znaki", "5 znaków", "12 znaków", "22 znaki", "101 znaków", "372 znaki"])


if __name__ == "__main__":
    unittest.main()
