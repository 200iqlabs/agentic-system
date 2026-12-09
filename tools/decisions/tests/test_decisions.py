"""Tests for tools/decisions — run with `tools/py -m unittest tools/decisions/tests/test_decisions.py`.

Each test builds a throwaway root with a small register in the shape of the architecture
register (six columns, D and R rows, a blank line inside the table, relative links from
`data/`), and the task contract the owners come from. What is checked is what a person
relies on: the files reproduce the table row for row, the statuses come out as classified,
a row nobody classified stops the migration, and a hand-written row in the view is never
lost to a regeneration.
"""

import contextlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE.parent))
import decisions  # noqa: E402

REG = "context/projects/ALPHA/data/register.md"
FOLDER = "context/projects/ALPHA/decisions"
HEADER = "| # | Data | Decyzja | Powód | Autor | Źródło |"
ROWS = [
    "| D1 | 2026-09-18 | **Export runs nightly.** See [the note](2026-09-17-note.md) | Cheap | Bob | talk |",
    "| R1 | 2026-09-18 | **Reguła:** links carry titles, see [plan](../deliverables/plan.md#a) | Ids say nothing | Bob | uwaga 10 |",
    "| D2 | 2026-09-19 | **Flat CSV, not JSON** | Simple | Bob (a) · Alice ma zdecydować (D69) | poz. 3 |",
    "",
    "| D3 | 2026-09-20 | **Old export rule.** **Zastąpiona przez D4 (21.09).** | — | Bob | [web](https://example.com/x) |",
    "| D4 | 2026-09-21 | **New export rule** replacing D3 | — | Alice 21.09, do potwierdzenia | poz. 4 |",
]
TEXT = "\n".join(["# Register", "", "**What it is.** Old prose.", "", HEADER, "|---|---|---|---|---|---|",
                  *ROWS, "", "## Earlier decisions", "", "- [Workshop](2026-09-17-note.md)", ""])
MIGRATION = {"proposed": ["D2", "D4"], "superseded": {"D3": ["D4"]}, "partial": [],
             "intro": "---\ndescription: view\n---\n\n# Register (view)\n\nFiles: [`decisions/`]({decisions}); "
                      "write with `--registry {registry}`.\n"}
SCHEMA = {"owners": ["alice", "bob"], "owner_labels": {"alice": "Alice", "bob": "Bob"},
          "default_owner": "alice"}


def remove_tree(path: Path) -> None:
    """shutil.rmtree that also takes git's read-only object files, which Windows refuses to delete."""
    def writable(func, target, _error):
        os.chmod(target, stat.S_IWRITE)
        func(target)
    shutil.rmtree(path, **({"onexc": writable} if sys.version_info >= (3, 12) else {"onerror": writable}))


def live_config(scheme: str) -> dict:
    """The repository's settings with the id scheme stated. The live value of `id_scheme` is the repository's choice
    (`entity-random` here, and in a client's repository from the start), so no fixture inherits it: every copy of the
    settings is made through this function and says which scheme the test is about."""
    config = yaml.safe_load(decisions.DEFAULT_CONFIG.read_text(encoding="utf-8"))
    config["id_scheme"] = scheme
    config["origin"]["required_from"] = "D1000"  # the test decisions come before the field, as they did here
    return config


def decisions_args(root: Path, config: Path):
    """The arguments `load_settings` reads, as the command line gives them; `config` is the settings file to read."""
    import argparse  # noqa: PLC0415
    return argparse.Namespace(root=str(root), registry=REG, decisions=None, config=str(config))


class Fixture(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(remove_tree, self.root)
        self.write(REG, TEXT)
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(SCHEMA, allow_unicode=True))
        # The settings every command runs on unless a test hands it its own: the sequential series, kept beside the root
        # so the throwaway repository holds nothing the test did not write.
        config_dir = Path(tempfile.mkdtemp())
        self.addCleanup(remove_tree, config_dir)
        self.base_config = config_dir / "sequential-config.yaml"
        self.base_config.write_text(yaml.safe_dump(live_config("sequential"), allow_unicode=True), encoding="utf-8")
        self.migration = self.root / "migration.yaml"
        self.set_migration(MIGRATION)

    def write(self, rel: str, text: str) -> None:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def read(self, rel: str) -> str:
        return (self.root / rel).read_text(encoding="utf-8")

    def set_migration(self, data: dict) -> None:
        self.migration.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")

    def run_cmd(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        args = [argv[0], "--root", str(self.root), "--registry", REG, *argv[1:]]
        if "--config" not in argv:
            args += ["--config", str(self.base_config)]
        if argv[0] == "migrate":
            args += ["--migration", str(self.migration)]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = decisions.main(args)
        return code, out.getvalue(), err.getvalue()

    def file_of(self, decision_id: str) -> str:
        code, out, _ = self.run_cmd("where", decision_id)
        self.assertEqual(code, 0)
        return out.strip()

    def header(self, decision_id: str) -> dict:
        text = self.read(self.file_of(decision_id))
        return yaml.safe_load(text.split("\n---\n", 1)[0][4:])


class MigrateTest(Fixture):
    def test_every_row_becomes_a_file_that_reproduces_it(self):
        code, out, err = self.run_cmd("migrate")
        self.assertEqual(code, 0, err)
        self.assertIn("5 decisions", out)
        files = sorted((self.root / "context/projects/ALPHA/decisions").glob("*.md"))
        self.assertEqual(len(files), 5)
        code, full, _ = self.run_cmd("view", "--full", "--stdout")
        self.assertEqual(code, 0)
        rows = [line for line in full.splitlines() if line.startswith("| D") or line.startswith("| R")]
        self.assertEqual(sorted(rows), sorted(r for r in ROWS if r))

    def test_statuses_owners_and_replacements(self):
        self.run_cmd("migrate")
        self.assertEqual(self.header("D1")["status"], "accepted")
        self.assertEqual((self.header("D2")["status"], self.header("D2")["owner"]), ("proposed", "alice"))
        self.assertEqual((self.header("D4")["status"], self.header("D4")["owner"]), ("proposed", "alice"))
        d3 = self.header("D3")
        self.assertEqual(d3["status"], "superseded")
        self.assertEqual(d3["superseded_by"], Path(self.file_of("D4")).stem)

    def test_links_are_moved_to_the_decisions_folder(self):
        self.run_cmd("migrate")
        d1 = self.read(self.file_of("D1"))
        self.assertIn("[the note](../data/2026-09-17-note.md)", d1)
        r1 = self.read(self.file_of("R1"))
        self.assertIn("[plan](../deliverables/plan.md#a)", r1)
        self.assertIn("[web](https://example.com/x)", self.read(self.file_of("D3")))

    def test_a_label_is_not_a_title(self):
        self.run_cmd("migrate")
        self.assertTrue(self.header("R1")["title"].startswith("Reguła: links carry titles"))
        self.assertEqual(self.header("D1")["title"], "Export runs nightly.")

    def test_the_view_keeps_the_intro_and_the_tail(self):
        self.run_cmd("migrate")
        view = self.read(REG)
        self.assertTrue(view.startswith("---\ndescription: view\n---"))
        self.assertIn("[`decisions/`](../decisions/)", view)
        self.assertIn(f"--registry {REG}", view)
        self.assertNotIn("Old prose", view)
        self.assertIn("## Earlier decisions", view.split("<!-- AUTO:END -->")[1])
        self.assertNotIn("| D2 |", view, "an open decision has no row in the view")
        self.assertNotIn("| D3 |", view, "a superseded decision has no row in the view (D759)")
        self.assertIn("2 otwartych (czekają na człowieka), 0 wdrożonych, 1 zastąpionych i 0 wycofanych", view)

    def test_dry_run_writes_nothing(self):
        code, out, _ = self.run_cmd("migrate", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("nothing written", out)
        self.assertEqual(self.read(REG), TEXT)
        self.assertFalse((self.root / "context/projects/ALPHA/decisions").exists())

    def test_an_unclassified_flagged_row_stops_the_migration(self):
        self.set_migration({**MIGRATION, "proposed": ["D2"]})
        code, _, err = self.run_cmd("migrate")
        self.assertEqual(code, 1)
        self.assertIn("D4: the row reads as open", err)
        self.assertEqual(self.read(REG), TEXT)

    def test_a_classified_row_the_text_does_not_flag_stops_it(self):
        self.set_migration({**MIGRATION, "partial": ["D1"]})
        code, _, err = self.run_cmd("migrate")
        self.assertEqual(code, 1)
        self.assertIn("D1: listed as replaced", err)

    def test_a_migrated_register_is_not_migrated_again(self):
        self.run_cmd("migrate")
        code, _, err = self.run_cmd("migrate")
        self.assertEqual(code, 1)
        self.assertIn("migrated before", err)


class ViewTest(Fixture):
    def setUp(self):
        super().setUp()
        self.run_cmd("migrate")

    def test_view_and_check_are_clean_after_migration(self):
        self.assertEqual(self.run_cmd("view")[1].split(":")[0], "view up to date")
        code, out, _ = self.run_cmd("check")
        self.assertEqual(code, 0, out)

    def test_the_view_leaves_out_the_closed_rows_and_list_prints_them(self):
        view = self.read(REG)
        self.assertNotIn("| D3 |", view)
        self.assertIn(f"decisions.py list --registry {REG} --status open|carried|closed", view)
        self.assertIn("| D1 |", view)
        self.assertNotIn("| D4 |", view)
        self.assertEqual(self.run_cmd("view")[1].split(":")[0], "view up to date")
        code, out, _ = self.run_cmd("list", "--status", "closed")
        self.assertEqual(code, 0)
        self.assertEqual([line.split(" | ")[:3] for line in out.splitlines()], [["D3", "2026-09-20", "zastąpiona przez D4"]])

    def test_the_settings_can_keep_every_row_in_the_view(self):
        config = live_config("sequential")
        config.update(closed_rows_in_view=True, open_rows_in_view=True, carried_rows_in_view=True)
        path = self.root / "keep.yaml"
        path.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
        code, out, err = self.run_cmd("view", "--config", str(path), "--stdout")
        self.assertEqual(code, 0, err)
        self.assertIn("| D3 | 2026-09-20 | zastąpiona przez [D4]", out)
        self.assertIn("| D2 | 2026-09-19 | otwarta — rozstrzyga Alice |", out)
        self.assertNotIn("Bez wierszy w tym widoku", out)

    def test_list_filters_by_state_words_and_date(self):
        def ids(*argv):
            code, out, err = self.run_cmd("list", *argv)
            self.assertEqual(code, 0, err)
            return [line.split(" | ")[0] for line in out.splitlines()]
        self.assertEqual(ids(), ["D1", "R1"], "the default is what the view shows: accepted and not carried out")
        self.assertEqual(ids("--status", "live"), ["D1", "D2", "D4", "R1"])
        self.assertEqual(ids("--status", "open"), ["D2", "D4"])
        self.assertEqual(ids("--status", "all"), ["D1", "D2", "D3", "D4", "R1"])
        self.assertEqual(ids("--match", "CSV", "--status", "open"), ["D2"])
        self.assertEqual(ids("--match", "export rule", "--status", "all"), ["D3", "D4"])
        self.assertEqual(ids("--since", "2026-09-20", "--status", "all"), ["D3", "D4"])
        self.assertEqual(ids("--limit", "1"), ["D1"])
        self.assertEqual(self.run_cmd("list", "--count")[1].strip(), "2")
        code, line = self.run_cmd("list", "--match", "nightly")[0:2]
        self.assertTrue(line.strip().endswith(self.file_of("D1")))
        self.assertEqual(self.run_cmd("list", "--status", "nonsense")[0], 2)

    # --- decisions carried out ---------------------------------------------------------------------

    def tasks_for_carried(self, **states):
        """Task files for `carried`: {id: (status, closed or '')}, in a folder named `tasks` under the throwaway root."""
        for task_id, (status, closed) in states.items():
            extra = f"closed: {closed}\n" if closed else ""
            self.write(f"context/projects/ALPHA/tasks/{task_id.lower()}.md",
                       f"---\nid: {task_id}\ntitle: \"t\"\nowner: bob\nstatus: {status}\npriority: normal\n"
                       f"created: 2026-10-01\n{extra}---\n\nBody.\n")

    def carry_by(self, decision_id, ids):
        path = self.root / self.file_of(decision_id)
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace("\n---\n", f'\nimplementation: "{ids}"\n---\n', 1), encoding="utf-8")

    def run_carried(self, *argv):
        """`carried` finds the views itself, so it is given settings whose `view` is this throwaway register."""
        config = live_config("sequential")
        config["view"] = "data/register.md"
        path = self.root / "carried-config.yaml"
        path.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = decisions.main(["carried", "--root", str(self.root), "--config", str(path), *argv])
        return code, out.getvalue(), err.getvalue()

    def test_carried_marks_a_decision_whose_tasks_are_all_done_and_the_view_leaves_it_out(self):
        self.tasks_for_carried(**{"LABS-1": ("done", "2026-10-05"), "LABS-2": ("done", "2026-10-09")})
        self.carry_by("D1", "LABS-1, LABS-2")
        self.assertIn("| D1 |", self.read(REG))
        code, out, err = self.run_carried()
        self.assertEqual(code, 0, err)
        self.assertEqual(out.splitlines()[0].split(" | ")[:3], ["D1", "2026-10-09", "LABS-1, LABS-2"])
        self.assertNotIn("implemented_on", self.read(self.file_of("D1")), "listing writes nothing")
        code, out, err = self.run_carried("--apply")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.header("D1")["implemented_on"].isoformat(), "2026-10-09")
        self.assertEqual(self.run_cmd("view")[0], 0)
        view = self.read(REG)
        self.assertNotIn("| D1 |", view)
        self.assertIn("1 wdrożonych", view)
        self.assertEqual(self.run_cmd("check")[0], 0)
        listed = self.run_cmd("list", "--status", "carried")[1]
        self.assertTrue(listed.startswith("D1 | 2026-09-18 | przyjęta, wdrożona 2026-10-09 |"), listed)
        self.assertEqual(self.run_carried()[1].strip(), "nothing newly carried out")

    def test_carried_waits_for_every_task_and_never_marks_a_standing_rule(self):
        self.tasks_for_carried(**{"LABS-1": ("done", "2026-10-05"), "LABS-2": ("open", "")})
        self.carry_by("D1", "LABS-1, LABS-2")
        self.carry_by("R1", "LABS-1")
        path = self.root / self.file_of("D4")
        path.write_text(path.read_text(encoding="utf-8").replace("\n---\n", '\nimplementation: "a standing rule"\n---\n', 1), encoding="utf-8")
        out = self.run_carried()[1]
        self.assertIn("R1 |", out)
        self.assertNotIn("D1 |", out, "one task is still open")
        self.assertNotIn("D4 |", out, "a reason is not a task")

    def test_check_names_a_carried_mark_the_tasks_no_longer_agree_with(self):
        self.tasks_for_carried(**{"LABS-1": ("done", "2026-10-05")})
        self.carry_by("D1", "LABS-1")
        self.run_carried("--apply")
        self.run_cmd("view")
        self.assertEqual(self.run_cmd("check")[0], 0)
        self.tasks_for_carried(**{"LABS-1": ("open", "")})
        decisions._CARRIER_STATES.clear()
        code, out, _ = self.run_cmd("check")
        self.assertEqual(code, 1)
        self.assertIn("`implemented_on` while a task `implementation` names is not done", out)

    def test_list_lead_adds_the_first_sentence_of_the_decision(self):
        code, out, err = self.run_cmd("list", "--lead", "20", "--match", "nightly")
        self.assertEqual(code, 0, err)
        lines = out.splitlines()
        self.assertTrue(lines[0].startswith("D1 | "))
        self.assertTrue(lines[1].startswith("  ↳ Export runs"), lines)
        self.assertLessEqual(len(lines[1]) - len("  ↳ "), 21)

    def test_new_takes_the_number_the_number_tool_counts(self):
        code, out, err = self.run_cmd("new", "--title", "A | piped title", "--origin", "direction", "--section", "Author=Bob 12.10")
        self.assertEqual(code, 0, err)
        path = out.splitlines()[0]
        self.assertEqual(out.splitlines()[1].split(" — ")[0], f"D5 written to {path}")  # the line the session register reads
        self.assertIn("D5", self.read(REG))
        self.assertIn("A \\| piped title", self.read(REG))
        self.assertEqual(self.run_cmd("check")[0], 1)  # the new file has no Decision section yet

    def settings_of_variant(self, variant):
        """The length standard's settings with the variant chosen, as the file the tool reads."""
        path = self.root / "text_length.yaml"
        text = decisions.TEXT_LENGTH.with_name("text_length.yaml").read_text(encoding="utf-8")
        path.write_text(re.sub(r"(?m)^variant: \w+", f"variant: {variant}", text), encoding="utf-8")
        saved = decisions.TEXT_LENGTH_SETTINGS
        decisions.TEXT_LENGTH_SETTINGS = path
        self.addCleanup(setattr, decisions, "TEXT_LENGTH_SETTINGS", saved)

    def test_a_title_over_the_length_standard_is_refused_where_the_variant_blocks_and_only_said_under_report(self):
        long_title = "Tytuł decyzji, który z pewnością nie mieści się w stu znakach limitu standardu długości tekstów systemu"
        self.assertGreater(len(long_title), 100)
        settled = ("--section", "Decision=Settled.", "--origin", "direction")
        self.settings_of_variant("a")
        code, _, err = self.run_cmd("new", "--title", long_title, *settled)
        self.assertEqual(code, 2)
        self.assertIn("limit is 100", err)
        self.assertNotIn("D5", self.read(REG), "nothing is written for a refused title")
        self.settings_of_variant("report")
        code, _, err = self.run_cmd("new", "--title", long_title, *settled)
        self.assertEqual(code, 0, err)
        self.assertIn("warning: the title is", err)

    def test_a_file_the_view_does_not_show_yet_holds_its_number(self):
        self.write("context/projects/ALPHA/decisions/written-by-hand.md", "---\nid: D9\ntitle: \"x\"\nstatus: accepted\n"
                   "date: 2026-10-12\n---\n\n## Decision\n\nx\n")
        settled = ("--section", "Decision=Settled.", "--origin", "direction")  # a file with no Decision would stop the next `new`
        code, out, err = self.run_cmd("new", "--title", "Rule", "--prefix", "R", *settled)
        self.assertEqual((code, out.splitlines()[1].split(" written")[0]), (0, "R2"), err)
        code, out, err = self.run_cmd("new", "--title", "Next one", *settled)
        self.assertEqual((code, out.splitlines()[1].split(" written")[0]), (0, "D10"), err)
        self.assertIn("warning:", err)  # the throwaway root is no git repository: HEAD and origin were not read
        self.assertEqual(self.run_cmd("new", "--title", "x", "--prefix", "X", *settled)[0], 2)

    def test_a_proposed_decision_names_who_decides(self):
        code, _, err = self.run_cmd("new", "--title", "Open one", "--status", "proposed")
        self.assertEqual(code, 2)
        self.assertIn("--owner", err)

    def test_a_hand_written_row_stops_the_view_and_adopt_moves_it_to_a_file(self):
        row = "| D9 | 2026-10-12 | **Late row** with [a link](2026-09-17-note.md) | why | Alice ma zdecydować | src |"
        self.write(REG, self.read(REG).replace("\n\n<!-- AUTO:END -->", "\n" + row + "\n\n<!-- AUTO:END -->"))
        code, _, err = self.run_cmd("view")
        self.assertEqual(code, 1)
        self.assertIn("row D9 in the old table's shape", err)
        self.assertEqual(self.run_cmd("check")[0], 1)
        code, out, err = self.run_cmd("adopt")
        self.assertEqual(code, 0, err)
        self.assertEqual((self.header("D9")["status"], self.header("D9")["owner"]), ("proposed", "alice"))
        self.assertIn("[a link](../data/2026-09-17-note.md)", self.read(self.file_of("D9")))
        self.assertNotIn(row, self.read(REG))
        self.assertEqual(self.run_cmd("check")[0], 0)

    def test_a_malformed_file_stops_the_view(self):
        self.write("context/projects/ALPHA/decisions/broken.md", "---\nid: D7\nstatus: maybe\n---\n\n## Decision\n\nx\n")
        code, _, err = self.run_cmd("view")
        self.assertEqual(code, 1)
        self.assertIn("status `maybe`", err)



class AllViewsTest(Fixture):
    """`view --all` and `check --all` — what the git synchronisation runs after it renumbered a decision."""

    def setUp(self):
        super().setUp()
        self.run_cmd("migrate")
        config = live_config("sequential")
        config["view"] = "data/register.md"
        # these tests read the wording and the links of a closed, an open and a carried-out row (hidden by default)
        config.update(closed_rows_in_view=True, open_rows_in_view=True, carried_rows_in_view=True)
        self.config = self.root / "decisions-config.yaml"
        self.config.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):  # the view as these settings word it, closed rows kept
            decisions.main(["view", "--all", "--root", str(self.root), "--config", str(self.config)])
        # A folder named `decisions` with no view beside it is no register: a tool's folder, say.
        self.write("tools/decisions/README.md", "# a tool\n")
        # The series register is kept beside the views once there are any.
        with contextlib.redirect_stdout(io.StringIO()):
            decisions.main(["series", "--root", str(self.root), "--config", str(self.config)])

    def run_all(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = decisions.main([*argv, "--all", "--root", str(self.root), "--config", str(self.config)])
        return code, out.getvalue(), err.getvalue()

    def renumber(self, old: str, new: str) -> None:
        """What the synchronisation's renumbering does: the file's `id` changes, the view's rows do not."""
        path = self.root / self.file_of(old)
        path.write_text(path.read_text(encoding="utf-8").replace(f"id: {old}\n", f"id: {new}\n"), encoding="utf-8")

    def test_a_renumbered_decision_is_found_and_the_view_regenerated(self):
        self.assertEqual(self.run_all("check")[0], 0)
        self.renumber("D4", "D7")
        code, out, _ = self.run_all("check")
        self.assertEqual(code, 1)
        self.assertIn(f"{REG}:", out)
        self.assertIn("run `view`", out)
        code, out, err = self.run_all("view")
        self.assertEqual(code, 0, err)
        self.assertIn("view regenerated", out)
        self.assertIn("| D7 |", self.read(REG))
        self.assertNotIn("| D4 |", self.read(REG))
        self.assertEqual(self.run_all("check")[0], 0)

    def test_a_view_that_refuses_is_named(self):
        self.write(REG, self.read(REG).replace("\n\n<!-- AUTO:END -->", "\n| D9 | 2026-10-12 | x | y |\n\n<!-- AUTO:END -->"))
        code, _, err = self.run_all("view")
        self.assertEqual(code, 1)
        self.assertIn(f"refused: {REG}", err)

    def test_all_takes_no_single_register(self):
        code, _, err = self.run_all("view", "--registry", REG)
        self.assertEqual(code, 2)
        self.assertIn("--all finds every view itself", err)

    def test_a_register_not_migrated_is_no_view(self):
        self.write(REG, TEXT)
        code, out, _ = self.run_all("check")
        self.assertEqual((code, out.strip()), (0, "no decision views"))


class SeriesTest(AllViewsTest):
    """One series of numbers over every entity: the series register and the number of `new` (LABS-773)."""

    COMPANY_VIEW = "company/data/register.md"

    def setUp(self):
        super().setUp()
        self.write(self.COMPANY_VIEW, "# Company register\n\n<!-- AUTO:START -->\n<!-- AUTO:END -->\n")
        self.series = yaml.safe_load(self.config.read_text(encoding="utf-8"))["series_register"]

    def call(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = decisions.main(argv)
        return code, out.getvalue(), err.getvalue()

    def series_rows(self) -> list[str]:
        return [line for line in self.read(self.series).splitlines() if line.startswith("| D")]

    def test_the_series_lists_every_entity(self):
        code, out, err = self.run_all("view")
        self.assertEqual(code, 0, err)
        before = self.series_rows()
        self.assertTrue(before)
        code, out, err = self.call(["new", "--root", str(self.root), "--config", str(self.config),
                              "--registry", self.COMPANY_VIEW, "--origin", "direction", "--title", "A company decision", "--id", "D99",
                              "--section", "Decision=A company decision."])
        self.assertEqual(code, 0, err)
        rows = self.series_rows()
        self.assertEqual(len(rows), len(before) + 1)
        self.assertTrue(any(r.startswith("| D99 |") and "| company |" in r for r in rows))

    def test_a_file_no_view_shows_yet_puts_the_series_behind(self):
        self.run_all("view")
        self.write("company/decisions/by-hand.md",
                   "---\nid: D98\ntitle: \"By hand\"\nstatus: accepted\ndate: 2026-10-12\n---\n\n## Decision\n\nx\n")
        code, out, _ = self.run_all("check")
        self.assertEqual(code, 1)
        self.assertIn("run `series`", out)

    def test_carry_none_writes_the_reason_into_the_header_and_nothing_else(self):
        self.run_all("view")
        code, out, err = self.call(["new", "--root", str(self.root), "--config", str(self.config),
                                    "--registry", self.COMPANY_VIEW, "--origin", "direction", "--title", "A standing rule", "--id", "D98",
                                    "--section", "Decision=A standing rule."])
        self.assertEqual(code, 0, err)
        path = self.root / "company/decisions/a-standing-rule.md"
        before = path.read_text(encoding="utf-8")
        code, out, err = self.call(["carry", "D98", "--none", "zasada stała", "--root", str(self.root),
                                    "--config", str(self.config)])
        self.assertEqual(code, 0, err)
        after = path.read_text(encoding="utf-8")
        self.assertIn('implementation: "zasada stała"', after)
        self.assertEqual(after.replace('implementation: "zasada stała"\n', ""), before)
        code, _, err = self.call(["carry", "D97", "--none", "x", "--root", str(self.root), "--config", str(self.config)])
        self.assertEqual(code, 1)
        self.assertIn("no decision file holds D97", err)

    def company_decision(self, decision_id: str, title: str, *extra: str) -> str:
        code, out, err = self.call(["new", "--root", str(self.root), "--config", str(self.config),
                                    "--registry", self.COMPANY_VIEW, "--origin", "direction", "--title", title, "--id", decision_id,
                                    "--section", f"Decision={title}.", *extra])
        self.assertEqual(code, 0, err)
        return out.splitlines()[0]

    def carry(self, *argv: str) -> tuple[int, str, str]:
        return self.call(["carry", *argv, "--root", str(self.root), "--config", str(self.config)])

    def test_an_accepted_decision_names_who_decided_it(self):
        self.run_all("view")
        rel = self.company_decision("D98", "Decided in the other's stead", "--owner", "alice", "--decided-by", "bob")
        head = self.read(rel).split("\n---\n", 1)[0]
        self.assertIn("owner: alice\ndecided_by: bob", head)
        code, _, err = self.call(["new", "--root", str(self.root), "--config", str(self.config),
                                  "--registry", self.COMPANY_VIEW, "--origin", "direction", "--title", "Nobody", "--id", "D97",
                                  "--section", "Decision=x.", "--decided-by", "zosia"])
        self.assertEqual(code, 2)
        self.assertIn("not a person of the task contract", err)

    def test_accept_turns_a_proposed_decision_into_an_accepted_one_and_names_who_decided(self):
        self.run_all("view")
        rel = self.company_decision("D98", "Waiting for Alice", "--status", "proposed", "--owner", "alice")
        self.assertIn("Alice", self.read(self.COMPANY_VIEW))
        code, out, err = self.call(["accept", "D98", "--decided-by", "bob", "--root", str(self.root),
                                    "--config", str(self.config), "--registry", self.COMPANY_VIEW])
        self.assertEqual(code, 0, err)
        head = yaml.safe_load(self.read(rel).split("\n---\n", 1)[0][4:])
        self.assertEqual((head["status"], head["owner"], head["decided_by"]), ("accepted", "alice", "bob"))
        row = next(line for line in self.read(self.COMPANY_VIEW).splitlines() if line.startswith("| D98 |"))
        self.assertIn("przyjęta", row)
        code, _, err = self.call(["accept", "D98", "--decided-by", "bob", "--root", str(self.root),
                                  "--config", str(self.config), "--registry", self.COMPANY_VIEW])
        self.assertEqual(code, 1)
        self.assertIn("only a proposed decision is accepted", err)
        code, out, err = self.call(["decided-by", "--json", "--root", str(self.root), "--config", str(self.config)])
        self.assertEqual(code, 0, err)
        counted = yaml.safe_load(out)
        self.assertEqual((counted["named"], counted["other"]), (1, 1))
        self.assertEqual(counted["by_owner"]["alice"], [{"id": "D98", "decided_by": "bob"}])

    def test_new_refuses_a_number_another_entity_holds(self):
        self.run_all("view")
        taken = self.series_rows()[0].split("|")[1].strip()
        code, _, err = self.call(["new", "--root", str(self.root), "--config", str(self.config),
                                  "--registry", self.COMPANY_VIEW, "--origin", "direction", "--title", "Twin", "--id", taken,
                                  "--section", "Decision=x."])
        self.assertEqual(code, 1)
        self.assertIn("one series of numbers covers the whole repository", err)
        self.assertFalse((self.root / "company/decisions").exists())

    def test_new_counts_no_number_while_the_series_does_not_regenerate(self):
        self.run_all("view")
        taken = self.series_rows()[0].split("|")[1].strip()
        self.write("company/decisions/twin.md",
                   f"---\nid: {taken}\ntitle: \"Twin\"\nstatus: accepted\ndate: 2026-10-12\n---\n\n## Decision\n\nx\n")
        code, _, err = self.call(["new", "--root", str(self.root), "--config", str(self.config),
                                  "--registry", self.COMPANY_VIEW, "--origin", "direction", "--title", "Next", "--section", "Decision=x."])
        self.assertEqual(code, 1)
        self.assertIn("no number can be counted safely", err)

    def test_new_with_a_wrong_argument_leaves_the_series_alone(self):
        self.run_all("view")
        self.write("company/decisions/by-hand.md",
                   "---\nid: D98\ntitle: \"By hand\"\nstatus: accepted\ndate: 2026-10-12\n---\n\n## Decision\n\nx\n")
        before = self.read(self.series)
        code, _, err = self.call(["new", "--root", str(self.root), "--config", str(self.config),
                                  "--registry", self.COMPANY_VIEW, "--origin", "direction", "--title", "Open", "--status", "proposed"])
        self.assertEqual(code, 2)
        self.assertEqual(self.read(self.series), before)

    def test_one_number_in_two_entities_is_refused(self):
        taken = self.series_rows()[0].split("|")[1].strip()
        self.write("company/decisions/twin.md",
                   f"---\nid: {taken}\ntitle: \"Twin\"\nstatus: accepted\ndate: 2026-10-12\n---\n\n## Decision\n\nx\n")
        code, out, err = self.call(["series", "--root", str(self.root), "--config", str(self.config)])
        self.assertEqual(code, 1)
        self.assertIn("one number in two decision files", err)

    # --- a decision that stopped holding: superseded across entities (D680), withdrawn (D681) -------------------

    def stop(self, decision_id: str, lines: str) -> str:
        """What a person writes into an accepted decision's header when it stops holding: its `status:` line replaced."""
        rel = self.file_of(decision_id)
        path = self.root / rel
        path.write_text(path.read_text(encoding="utf-8").replace("status: accepted\n", lines), encoding="utf-8")
        return rel

    def view_row(self, decision_id: str, view: str = REG) -> str:
        return next(line for line in self.read(view).splitlines() if line.startswith(f"| {decision_id} |"))

    def check_registry(self) -> tuple[int, str, str]:
        return self.call(["check", "--root", str(self.root), "--config", str(self.config), "--registry", REG])

    def test_a_decision_superseded_by_a_number_of_another_entity(self):
        self.run_all("view")
        theirs = self.company_decision("D98", "Replacing it")
        ours = Path(self.file_of("D4")).name
        self.stop("D1", "status: superseded\nsuperseded_by: [D4, D98]\n")
        code, out, err = self.run_all("view")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.view_row("D1"), f"| D1 | 2026-09-18 | zastąpiona przez [D4](../decisions/{ours}), "
                                              f"[D98](../../../../{theirs}) | [Export runs nightly.](../decisions/"
                                              f"{Path(self.file_of('D1')).name}) |")
        series = next(r for r in self.series_rows() if r.startswith("| D1 |"))
        self.assertIn("| ALPHA | zastąpiona przez D4, D98 |", series)
        self.assertEqual(self.run_all("check")[0], 0)
        self.assertEqual(self.check_registry()[0], 0)

    def test_a_number_no_decision_of_the_series_holds_is_reported(self):
        self.run_all("view")
        rel = self.stop("D1", "status: superseded\nsuperseded_by: D999\n")
        code, out, err = self.run_all("view")  # the view still regenerates: a number is judged over the repository
        self.assertEqual(code, 0, err)
        self.assertIn("| zastąpiona przez D999 |", self.view_row("D1"))
        problem = f"{rel}: superseded_by `D999` names no decision of the series"
        code, out, _ = self.run_all("check")
        self.assertEqual(code, 1)
        self.assertIn(problem, out)
        code, out, _ = self.check_registry()
        self.assertEqual(code, 1)
        self.assertIn(problem, out)

    def test_a_file_name_still_names_a_file_of_the_same_folder(self):
        self.run_all("view")
        rel = self.stop("D1", "status: superseded\nsuperseded_by: no-such-file\n")
        code, out, _ = self.run_all("check")
        self.assertEqual(code, 1)
        self.assertIn(f"{rel}: superseded_by `no-such-file` names no file in {FOLDER}", out)
        self.assertEqual(self.run_all("view")[0], 1)

    def test_a_withdrawn_decision_names_the_day_it_stopped_holding(self):
        self.run_all("view")
        rel = self.stop("D1", "status: withdrawn\nwithdrawn_on: 2026-10-01\n")
        code, out, err = self.run_all("view")
        self.assertEqual(code, 0, err)
        self.assertIn("| D1 | 2026-09-18 | wycofana 2026-10-01 |", self.view_row("D1"))
        self.assertIn("| ALPHA | wycofana 2026-10-01 |", next(r for r in self.series_rows() if r.startswith("| D1 |")))
        self.assertEqual(self.run_all("check")[0], 0)
        code, _, err = self.carry("D1", "--none", "x")
        self.assertEqual(code, 1)
        self.assertIn("D1 is withdrawn", err)
        settings = decisions.load_settings(decisions_args(self.root, self.base_config))
        d = decisions.parse_decision(self.read(rel), None, settings)
        self.assertEqual((d.status, d.withdrawn_on, d.problems), ("withdrawn", "2026-10-01", []))
        rendered = decisions.render_decision(d, settings.sections)
        self.assertIn("date: 2026-09-18\nwithdrawn_on: 2026-10-01\n---\n", rendered)
        self.assertEqual(decisions.render_decision(decisions.parse_decision(rendered, None, settings), settings.sections),
                         rendered)  # the day reads back as written, not as YAML's date

    def test_a_withdrawn_decision_without_its_day_is_a_problem(self):
        self.run_all("view")
        rel = self.stop("D1", "status: withdrawn\n")
        code, out, _ = self.run_all("check")
        self.assertEqual(code, 1)
        self.assertIn(f"{rel}: withdrawn without withdrawn_on", out)
        self.stop("R1", "status: withdrawn\nwithdrawn_on: 1.10.2026\n")
        self.assertIn("withdrawn_on `1.10.2026` is not YYYY-MM-DD", self.run_all("check")[1])


class OriginTest(Fixture):
    """Where a decision came from — `origin` and `source_event`, written by `new` and checked by `check`
    (D546, LABS-837). The settings here require it from D5 on, so the migrated D1–D4 stand for the files written
    before the field existed, which are not filled in backwards."""

    EVENT = "EV-20261013T101500.000Z-alice-ab12"

    def setUp(self):
        super().setUp()
        self.run_cmd("migrate")
        config = live_config("sequential")
        config["origin"]["required_from"] = "D5"
        self.config = self.root / "decisions-config.yaml"
        self.config.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
        self.write("tools/events/schema.yaml", "events_dir: events\n")
        self.write("events/2026/10/stream.jsonl", json.dumps({"id": self.EVENT, "typ": "obejscie"}) + "\n")
        self.write("context/projects/ALPHA/tasks/incident.md",
                   "---\nid: LABS-7\ntitle: \"Incident\"\nowner: alice\nstatus: todo\n---\n\nx\n")
        self.write("context/projects/ALPHA/tasks/_archive/old.md",
                   "---\nid: LABS-6\ntitle: \"Old\"\nowner: alice\nstatus: done\n---\n\nx\n")
        self.write("data/rejestr-miar.yaml", "measures: []\n")

    def new(self, title: str, *extra: str) -> tuple[int, str, str]:
        return self.run_cmd("new", "--config", str(self.config), "--title", title, "--section", f"Decision={title}.",
                            *extra)

    def check(self) -> tuple[int, str, str]:
        return self.run_cmd("check", "--config", str(self.config))

    def files(self) -> int:
        return len(list((self.root / FOLDER).glob("*.md")))

    def by_hand(self, name: str, decision_id: str, *header: str) -> None:
        self.write(f"{FOLDER}/{name}.md", f"---\nid: {decision_id}\ntitle: \"{name}\"\nstatus: accepted\n"
                   f"date: 2026-10-14\n" + "".join(f"{line}\n" for line in header) + "---\n\n## Decision\n\nx\n")

    def test_new_asks_where_the_decision_came_from(self):
        code, _, err = self.new("No origin")
        self.assertEqual(code, 2)
        self.assertIn("where did the decision come from? --origin incident|measurement|direction", err)
        self.assertIn("--origin-event", err)
        self.assertEqual(self.new("Gossip", "--origin", "plotka")[0], 2)
        self.assertEqual(self.files(), 5)

    def test_an_incident_and_a_measurement_name_their_event(self):
        for kind in ("incident", "measurement"):
            code, _, err = self.new(f"A {kind}", "--origin", kind)
            self.assertEqual(code, 2, kind)
            self.assertIn("names the event it rests on", err)
        self.assertEqual(self.files(), 5)

    def test_an_event_that_names_nothing_is_refused_before_anything_is_written(self):
        for ref, why in (("LABS-8", "no task, live or archived, holds LABS-8"),
                         ("EV-20261013T101500.000Z-alice-zz99", "no entry EV-20261013T101500.000Z-alice-zz99"),
                         ("data/nowhere.md", "neither an entry of the events ledger"),
                         ("D539", "neither an entry of the events ledger"),
                         ("../outside.md", "neither an entry of the events ledger")):
            code, _, err = self.new("Bad event", "--origin", "incident", "--origin-event", ref)
            self.assertEqual(code, 1, ref)
            self.assertIn(why, err)
        self.assertEqual(self.files(), 5)

    def test_new_writes_the_origin_and_check_reads_it_clean(self):
        cases = [("From the ledger", "incident", self.EVENT), ("From a task", "incident", "LABS-7"),
                 ("From a measure", "measurement", "data/rejestr-miar.yaml"),
                 ("From an archived task", "measurement", "context/projects/ALPHA/tasks/old.md"),
                 ("A direction", "direction", None)]
        for n, (title, kind, ref) in enumerate(cases, start=5):
            code, out, err = self.new(title, "--origin", kind, *(["--origin-event", ref] if ref else []))
            self.assertEqual(code, 0, err)
            head = self.header(f"D{n}")
            self.assertEqual((head["origin"], head.get("source_event")), (kind, ref))
        code, out, _ = self.check()
        self.assertEqual(code, 0, out)

    def test_check_requires_the_origin_from_its_number_on_and_checks_every_value(self):
        self.by_hand("no-origin", "D6")
        self.by_hand("odd-kind", "D7", "origin: plotka")
        self.by_hand("incident-alone", "D8", "origin: incident")
        self.by_hand("dead-event", "D9", "origin: direction", 'source_event: "LABS-99"')
        self.by_hand("event-alone", "D10", 'source_event: "LABS-7"')
        self.by_hand("old-with-odd-kind", "R2", "origin: plotka")
        code, out, _ = self.check()
        self.assertEqual(code, 1)
        problems = {line.split(":", 1)[0].rsplit("/", 1)[-1]: line for line in out.splitlines()
                    if line.startswith(FOLDER + "/")}
        self.assertIn("no `origin` — a decision from D5 on", problems["no-origin.md"])
        self.assertIn("`plotka` is not one of incident, measurement, direction", problems["odd-kind.md"])
        self.assertIn("with no `source_event`", problems["incident-alone.md"])
        self.assertIn("no task, live or archived, holds LABS-99", problems["dead-event.md"])
        self.assertIn("`source_event` with no `origin`", problems["event-alone.md"])
        self.assertIn("`plotka` is not one of", problems["old-with-odd-kind.md"])  # a value is checked below the number too
        self.assertFalse([name for name in problems if name not in {"no-origin.md", "odd-kind.md", "incident-alone.md",
                                                                    "dead-event.md", "event-alone.md",
                                                                    "old-with-odd-kind.md"}])

    def test_an_old_kind_says_what_it_was_renamed_to(self):
        self.by_hand("old-kind", "D11", "origin: kierunek")
        code, out, _ = self.check()
        self.assertEqual(code, 1)
        self.assertIn("`kierunek` is not one of incident, measurement, direction (the old name of `direction`)", out)

    def test_a_missing_origin_stops_no_view(self):
        """The origin is the check's: a decision written by hand without it is reported, and the view, the series and
        the next `new` go on — the pre-commit hook regenerates views from such files too."""
        self.by_hand("no-origin", "D6")
        code, _, err = self.run_cmd("view", "--config", str(self.config))
        self.assertEqual(code, 0, err)
        self.assertIn("| D6 |", self.read(REG))
        code, _, err = self.new("Next", "--origin", "direction")
        self.assertEqual(code, 0, err)


class OldShapeTest(Fixture):
    """A decision file still in the old shape — Polish header keys and section names, as the old tool wrote it and as
    another station's commit can still bring it (LABS-1098) — is never read as if it were new and never dropped from a
    view in silence: every command that reads it names the file, the old names and the command that migrates it."""

    OLD = ("---\nid: D50\ntitle: \"Written by the old tool\"\nstatus: accepted\ndate: 2026-10-20\nrozstrzygnal: bob\n"
           "pochodzenie: kierunek\nwdrozenie: \"LABS-7\"\n---\n\n## Decyzja\n\nx\n\n## Powód\n\ny\n\n## Autor\n\nz\n\n"
           "## Źródło\n\nw\n")
    FILE = f"{FOLDER}/old-tool.md"

    def setUp(self):
        super().setUp()
        self.run_cmd("migrate")

    @unittest.skip("(b) polecenie migracji starego kształtu to nasz skrypt; konfiguracja startowa go nie ma (`migration` puste)")
    def test_check_names_the_old_names_and_the_migration_command(self):
        self.write(self.FILE, self.OLD)
        code, out, _ = self.run_cmd("check")
        self.assertEqual(code, 1)
        line = next(line for line in out.splitlines() if "old-tool.md" in line)
        for fragment in ("old shape", "`rozstrzygnal` (now `decided_by`)", "`pochodzenie` (now `origin`)",
                         "`wdrozenie` (now `implementation`)", "`Decyzja` (now `Decision`)", "`Źródło` (now `Source`)",
                         f"migruj_decyzje.py . --write --paths {self.FILE}"):
            self.assertIn(fragment, line)
        self.assertNotIn("no `Decision` section", line, "one finding says it all")

    def test_view_list_and_new_refuse_instead_of_leaving_the_file_out(self):
        self.write(self.FILE, self.OLD)
        for argv in (("view",), ("list",), ("new", "--title", "Next", "--origin", "direction")):
            code, _, err = self.run_cmd(*argv)
            self.assertEqual(code, 1, argv)
            self.assertIn("old shape", err)
            self.assertIn(self.FILE, err)
        self.assertNotIn("| D50 |", self.read(REG))

    def test_a_file_with_one_old_key_is_old_even_when_its_sections_are_new(self):
        self.write(self.FILE, self.OLD.replace("## Decyzja", "## Decision").replace("## Powód", "## Reason")
                   .replace("## Autor", "## Author").replace("## Źródło", "## Source"))
        code, out, _ = self.run_cmd("check")
        self.assertEqual(code, 1)
        line = next(line for line in out.splitlines() if "old-tool.md" in line)
        self.assertIn("header key", line)
        self.assertNotIn("section", line)

    def test_a_stale_command_says_what_to_write_instead(self):
        code, _, err = self.run_cmd("new", "--title", "Stale", "--origin", "kierunek")
        self.assertEqual(code, 2)
        self.assertIn("the old name of `direction`", err)
        code, _, err = self.run_cmd("new", "--title", "Stale", "--origin", "direction", "--section", "Decyzja=x")
        self.assertEqual(code, 2)
        self.assertIn("`Decyzja` is the old name of `Decision`", err)
        self.assertEqual(len(list((self.root / FOLDER).glob("*.md"))), 5)

    def test_the_new_shape_reads_clean(self):
        self.write(self.FILE, self.OLD.replace("rozstrzygnal", "decided_by").replace("pochodzenie: kierunek", "origin: direction")
                   .replace("wdrozenie", "implementation").replace("## Decyzja", "## Decision")
                   .replace("## Powód", "## Reason").replace("## Autor", "## Author").replace("## Źródło", "## Source"))
        self.assertEqual(self.run_cmd("view")[0], 0)
        self.assertIn("| D50 |", self.read(REG))


def git_env() -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"})
    return env


class StageVerifyTest(Fixture):
    """The pre-commit hook's mode (`stage`) and the after-the-fact check (`verify`), in a git repository."""

    def setUp(self):
        super().setUp()
        # The task registry generator lends its git helpers and reads the full task contract.
        schema = yaml.safe_load((REPO / "tools" / "tasks" / "schema.yaml").read_text(encoding="utf-8"))
        schema["entity_roots"] = ["context/projects"]
        schema["departments"] = {"roots": ["departments"], "marker": "box.yaml"}
        schema.pop("company", None)
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(schema, allow_unicode=True))
        self.run_cmd("migrate")
        config = live_config("sequential")
        config["view"] = "data/register.md"
        # these tests read the wording and the links of a closed, an open and a carried-out row (hidden by default)
        config.update(closed_rows_in_view=True, open_rows_in_view=True, carried_rows_in_view=True)
        self.config = self.root / "decisions-config.yaml"
        self.config.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):  # the view as these settings word it, closed rows kept
            decisions.main(["view", "--all", "--root", str(self.root), "--config", str(self.config)])
        # The series register is committed beside the views, as in the repository.
        self.series = config["series_register"]
        with contextlib.redirect_stdout(io.StringIO()):
            decisions.main(["series", "--root", str(self.root), "--config", str(self.config)])
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-qm", "start")

    def git(self, *args: str) -> str:
        proc = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false",
                               "-c", "init.defaultBranch=main", *args], cwd=self.root, capture_output=True,
                              text=True, encoding="utf-8", env=git_env())
        if proc.returncode != 0:
            raise AssertionError(f"git {args}: {proc.stderr}")
        return proc.stdout

    def process(self, *argv: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(HERE.parent / "decisions.py"), *argv, "--root", str(self.root),
                               "--config", str(self.config)], cwd=self.root, capture_output=True, text=True,
                              encoding="utf-8", env=git_env())

    def decision(self, name: str, decision_id: str, title: str) -> str:
        rel = f"{FOLDER}/{name}.md"
        self.write(rel, f"---\nid: {decision_id}\ntitle: \"{title}\"\nstatus: accepted\ndate: 2026-10-12\n---\n\n"
                        f"## Decision\n\n{title}\n")
        return rel

    def test_stage_regenerates_the_view_from_the_index_only(self):
        mine = self.decision("mine", "D5", "Committed now")
        self.decision("theirs", "D6", "Another session, not committed")
        intro = self.read(REG).replace("# Register (view)", "# Register (view) — EDITED by another session")
        self.write(REG, intro)
        self.git("add", mine)

        proc = self.process("stage")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(sorted(proc.stdout.split()), sorted([REG, self.series]))
        staged = self.git("show", f":{REG}")
        self.assertIn("Committed now", staged)
        self.assertNotIn("Another session", staged)
        self.assertNotIn("EDITED", staged)
        work = self.read(REG)
        self.assertIn("EDITED", work)
        self.assertIn("Another session", work)  # for the eye, never staged
        series = self.git("show", f":{self.series}")
        self.assertIn("| D5 |", series)
        self.assertNotIn("| D6 |", series)
        self.assertIn("| D6 |", self.read(self.series))  # for the eye, never staged

    def test_stage_regenerates_a_series_register_staged_alone(self):
        before = self.read(self.series)
        self.write(self.series, before.replace("<!-- AUTO:END -->", "| D77 | 2026-10-13 | x | y | z |\n<!-- AUTO:END -->"))
        self.git("add", self.series)
        proc = self.process("stage")
        self.assertEqual((proc.returncode, proc.stdout.strip()), (0, self.series), proc.stderr)
        self.assertEqual(self.git("show", f":{self.series}"), before)

    def test_stage_is_silent_when_no_decision_moves(self):
        self.write("context/projects/ALPHA/data/note.md", "x\n")
        self.git("add", "-A")
        proc = self.process("stage")
        self.assertEqual((proc.returncode, proc.stdout, proc.stderr), (0, "", ""))

    def test_stage_never_blocks_and_never_drops_a_hand_written_row(self):
        row = "| D9 | 2026-10-12 | **Late** | why | Bob | src |"
        self.write(REG, self.read(REG).replace("\n\n<!-- AUTO:END -->", "\n" + row + "\n\n<!-- AUTO:END -->"))
        self.git("add", REG, self.decision("mine", "D5", "Committed now"))
        proc = self.process("stage")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("cannot be regenerated", proc.stderr)
        self.assertIn(row, self.git("show", f":{REG}"))
        self.assertIn(row, self.read(REG))

    def test_verify_names_a_view_a_commit_left_stale_and_is_clean_after_stage(self):
        self.assertEqual((self.process("verify").returncode, self.process("verify").stdout), (0, ""))
        self.git("add", self.decision("mine", "D5", "Without the hook"))
        self.git("commit", "-qm", "no hook")
        proc = self.process("verify")
        self.assertEqual((proc.returncode, proc.stdout), (1, "\n".join(sorted([self.series, REG])) + "\n"))
        self.git("add", self.decision("next", "D6", "With the hook"))
        self.assertEqual(self.process("stage").returncode, 0)
        self.git("commit", "-qm", "with the hook")
        proc = self.process("verify")
        self.assertEqual((proc.returncode, proc.stdout), (0, ""), proc.stderr)

    def test_a_successor_of_another_entity_renders_alike_from_the_index_and_from_the_working_tree(self):
        """The view a commit touches is regenerated from every view and decision file the index holds (D680): a
        successor named by a number another entity holds gets the same link in the commit as in the working tree."""
        self.write("company/data/register.md", "# Company register\n\n<!-- AUTO:START -->\n<!-- AUTO:END -->\n")
        self.write("company/decisions/elsewhere.md", "---\nid: D50\ntitle: \"Elsewhere\"\nstatus: accepted\n"
                                                     "date: 2026-10-12\n---\n\n## Decision\n\nElsewhere\n")
        self.assertEqual(self.process("view", "--all").returncode, 0)
        self.git("add", "-A")
        self.git("commit", "-qm", "the company's decision")
        rel = f"{FOLDER}/replaced.md"
        self.write(rel, "---\nid: D5\ntitle: \"Replaced elsewhere\"\nstatus: superseded\ndate: 2026-10-12\n"
                        "superseded_by: D50\n---\n\n## Decision\n\nReplaced elsewhere\n")
        self.git("add", rel)
        proc = self.process("stage")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(sorted(proc.stdout.split()), sorted([REG, self.series]))
        link = "zastąpiona przez [D50](../../../../company/decisions/elsewhere.md)"
        self.assertIn(link, self.git("show", f":{REG}"))
        self.assertIn(link, self.read(REG))
        self.git("commit", "-qm", "with the hook")
        proc = self.process("verify")
        self.assertEqual((proc.returncode, proc.stdout), (0, ""), proc.stderr)
        self.assertEqual(self.process("check", "--all").returncode, 0)

    def test_verify_cannot_check_an_unknown_ref(self):
        proc = self.process("verify", "--ref", "no-such-ref")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("could not check", proc.stderr)


class BeforeMigrationTest(Fixture):
    def test_the_first_decision_of_a_new_entity_writes_its_view(self):
        view = self.root / "context/projects/NEWONE/data/rejestr-decyzji.md"
        self.assertFalse(view.exists())
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = decisions.main(["new", "--root", str(self.root), "--config", str(self.base_config),
                                   "--registry", "context/projects/NEWONE/data/rejestr-decyzji.md",
                                   "--title", "First of all", "--origin", "direction", "--id", "D900"])
        self.assertEqual(code, 0, err.getvalue())
        text = view.read_text(encoding="utf-8")
        self.assertIn("First of all", text)
        self.assertIn("description:", text)
        self.assertEqual(len(list((self.root / "context/projects/NEWONE/decisions").glob("*.md"))), 1)

    def test_new_refuses(self):
        code, _, err = self.run_cmd("new", "--title", "Too early", "--origin", "direction")
        self.assertEqual(code, 1)
        self.assertIn("not a generated view yet", err)
        self.assertEqual(list((self.root / "context/projects/ALPHA").glob("decisions/*.md")), [])

    def test_the_number_tool_reads_the_table(self):
        settings = decisions.load_settings(decisions_args(self.root, self.base_config))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(decisions.next_id(settings, "D"), "D5")
            self.assertEqual(decisions.next_id(settings, "R"), "R2")


# --- a drawn id: `<entity prefix>-D<NNNN>` under `id_scheme: entity-random` (D943) -------------------------------------

NEUTRAL_SCHEMA = REPO / "tools" / "_neutral" / "tools" / "tasks" / "schema.yaml"
VIEW_EMPTY = "# Rejestr decyzji (widok)\n\n<!-- AUTO:START -->\n<!-- AUTO:END -->\n"


class Draws:
    """A stand-in for the generator of draws: hands out the numbers given, in order, then the last one forever."""

    def __init__(self, *numbers: int):
        self.numbers = list(numbers)

    def randint(self, low: int, high: int) -> int:
        number = self.numbers.pop(0) if len(self.numbers) > 1 else self.numbers[0]
        assert low <= number <= high
        return number


class DrawnIdTest(unittest.TestCase):
    """A client's repository: the company `org`, the department ALPHA `alpha` with its project BETA, and the registry
    of no entity under the foundation's `sa` — each with a view of its decisions. `new` draws `<prefix>-D<NNNN>`."""

    DEPARTMENT = "departments/ALPHA"
    COMPANY_VIEW = "company/data/rejestr-decyzji.md"
    DEPARTMENT_VIEW = "departments/ALPHA/data/rejestr-decyzji.md"
    PROJECT_VIEW = "departments/ALPHA/projects/BETA/data/rejestr-decyzji.md"
    REGISTRY_VIEW = "registry/data/rejestr-decyzji.md"

    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(remove_tree, self.root)
        schema = yaml.safe_load(NEUTRAL_SCHEMA.read_text(encoding="utf-8"))
        schema.pop("template_example_entity", None)
        schema.update(entity_roots=[], company="company", foundation_prefix="sa", registry_path="registry/tasks",
                      departments={"roots": ["departments"], "marker": "box.yaml", "projects_dir": "projects"})
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(schema, allow_unicode=True))
        self.write("company/status.md", "# Firma\n")
        self.write("company/company.yaml", "prefix: org\n")
        self.write(f"{self.DEPARTMENT}/box.yaml", "name: ALPHA\nprefix: alpha\n")
        self.write(f"{self.DEPARTMENT}/projects/BETA/status.md", "# Beta\n")
        for view in (self.COMPANY_VIEW, self.DEPARTMENT_VIEW, self.PROJECT_VIEW, self.REGISTRY_VIEW):
            self.write(view, VIEW_EMPTY)
        config = live_config("entity-random")
        config["origin"]["required_from"] = "D1"
        self.config = self.write("decisions-config.yaml", yaml.safe_dump(config, allow_unicode=True))
        if str(decisions.NUMBER_TOOL) not in sys.path:
            sys.path.insert(0, str(decisions.NUMBER_TOOL))
        import decision_number  # noqa: PLC0415 — puts tools/tasks on the path for id_alloc
        decision_number._id_alloc()
        import id_alloc  # noqa: PLC0415
        self.id_alloc = id_alloc
        self.draws(4821)

    def draws(self, *numbers: int) -> None:
        saved = self.id_alloc.RNG
        self.id_alloc.RNG = Draws(*numbers)
        self.addCleanup(setattr, self.id_alloc, "RNG", saved)

    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def read(self, rel: str) -> str:
        return (self.root / rel).read_text(encoding="utf-8")

    def call(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = decisions.main([*argv, "--root", str(self.root), "--config", str(self.config)])
        return code, out.getvalue(), err.getvalue()

    def new(self, view: str, title: str, *extra: str) -> tuple[int, str, str]:
        return self.call("new", "--registry", view, "--title", title, "--origin", "direction",
                         "--section", f"Decision={title}.", *extra)

    def by_hand(self, folder: str, name: str, decision_id: str, date: str = "2026-10-20", *header: str) -> None:
        self.write(f"{folder}/{name}.md", f"---\nid: {decision_id}\ntitle: \"{name}\"\nstatus: accepted\ndate: {date}\n"
                   + "".join(f"{line}\n" for line in header) + "---\n\n## Decision\n\nx\n")

    def test_both_shapes_are_ids_and_only_these(self):
        settings = decisions.Settings(root=self.root, registry=self.root / self.COMPANY_VIEW,
                                      decisions=self.root / "company/decisions",
                                      config=yaml.safe_load(self.config.read_text(encoding="utf-8")))
        for good in ("D943", "R7", "org-D4821", "example-department-D1307"):
            self.assertTrue(settings.id_re.fullmatch(good), good)
        for bad in ("org-D482", "org-D48210", "org-R1234", "Org-D4821", "org-4821", "D", "org-"):
            self.assertFalse(settings.id_re.fullmatch(bad), bad)
        self.assertEqual(settings.id_re.fullmatch("org-D4821").groups(), ("D", "4821"))
        self.assertTrue(decisions.is_drawn("alpha-D1000"))
        self.assertFalse(decisions.is_drawn("D1000"))

    def test_new_draws_under_the_prefix_of_the_entity_the_decision_goes_to(self):
        expected = {self.COMPANY_VIEW: "org-D4821", self.DEPARTMENT_VIEW: "alpha-D4821",
                    self.PROJECT_VIEW: "alpha-D5000", self.REGISTRY_VIEW: "sa-D4821"}
        self.draws(4821, 4821, 4821, 5000, 4821)   # the project's first draw is the department's, taken: drawn again
        for view, want in expected.items():
            code, out, err = self.new(view, f"Decyzja {want}")
            self.assertEqual(code, 0, err)
            path = out.splitlines()[0]
            self.assertEqual(out.splitlines()[1].split(" — ")[0], f"{want} written to {path}")
            self.assertIn(f"id: {want}\n", self.read(path))
            self.assertIn(f"| {want} |", self.read(view))
        series = self.read("registry/decisions/_index.md")
        for want in expected.values():
            self.assertIn(f"| {want} |", series)
        code, out, err = self.call("check", "--all")
        self.assertEqual(code, 0, out + err)

    def test_a_department_with_a_number_prefix_draws_its_decisions_under_it(self):
        """The Acme box (`prefix: acme`, `number_prefix: sales`): its decisions, and its projects' and collection
        entities', are `sales-D<NNNN>`; the word of its skills and roles is not in them. Decisions take the prefix
        from the same place as tasks (`id_alloc.entity_prefix`)."""
        self.write(f"{self.DEPARTMENT}/box.yaml", "name: ALPHA\nprefix: alpha\nnumber_prefix: sales\n"
                   "collections:\n  clients:\n    shape: folder\n")
        self.write(f"{self.DEPARTMENT}/clients/GAMMA/status.md", "# Gamma\n")
        collection_view = f"{self.DEPARTMENT}/clients/GAMMA/data/rejestr-decyzji.md"
        self.write(collection_view, VIEW_EMPTY)
        expected = {self.DEPARTMENT_VIEW: "sales-D4821", self.PROJECT_VIEW: "sales-D5000",
                    collection_view: "sales-D6000", self.COMPANY_VIEW: "org-D4821"}
        self.draws(4821, 4821, 5000, 6000, 4821)
        for view, want in expected.items():
            code, out, err = self.new(view, f"Decyzja {want}")
            self.assertEqual(code, 0, err)
            self.assertEqual(out.splitlines()[1].split(" — ")[0], f"{want} written to {out.splitlines()[0]}")
            self.assertIn(f"id: {want}\n", self.read(out.splitlines()[0]))
            self.assertNotIn("alpha-D", self.read(view))
        code, out, err = self.call("check", "--all")
        self.assertEqual(code, 0, out + err)

    def test_an_id_a_file_holds_is_drawn_again(self):
        self.by_hand("company/decisions", "earlier", "org-D4821", "2026-10-20", "origin: direction")
        self.call("view", "--all")
        self.draws(4821, 4821, 7300)
        code, out, err = self.new(self.COMPANY_VIEW, "Druga")
        self.assertEqual(code, 0, err)
        self.assertEqual(out.splitlines()[1].split(" written")[0], "org-D7300")

    def test_an_entity_with_no_prefix_is_refused_and_nothing_written(self):
        self.write("company/company.yaml", "processes: []\n")
        code, _, err = self.new(self.COMPANY_VIEW, "Bez prefiksu")
        self.assertEqual(code, 1)
        self.assertIn("company/company.yaml", err)
        self.assertEqual(list((self.root / "company").glob("decisions/*.md")), [])

    def test_only_the_decision_series_is_drawn(self):
        code, _, err = self.new(self.COMPANY_VIEW, "Reguła", "--prefix", "R")
        self.assertEqual(code, 2)
        self.assertIn("only the series D", err)

    def test_an_unknown_scheme_is_unusable(self):
        config = yaml.safe_load(self.config.read_text(encoding="utf-8"))
        config["id_scheme"] = "random"
        self.config.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
        code, _, err = self.new(self.COMPANY_VIEW, "Zły przełącznik")
        self.assertEqual(code, 2)
        self.assertIn("`id_scheme: random`", err)

    def test_the_view_lists_the_series_by_number_then_drawn_ids_by_date(self):
        folder = "company/decisions"
        self.by_hand(folder, "late", "org-D1000", "2026-10-22", "origin: direction")
        self.by_hand(folder, "early", "org-D9000", "2026-10-21", "origin: direction")
        self.by_hand(folder, "old", "D3", "2026-09-01")
        self.assertEqual(self.call("view", "--all")[0], 0)
        rows = [line.split(" | ")[0] for line in self.read(self.COMPANY_VIEW).splitlines() if line.startswith("| ")
                and not line.startswith("| #")]
        self.assertEqual(rows, ["| D3", "| org-D9000", "| org-D1000"])

    def test_a_drawn_decision_carries_its_origin_whatever_the_number(self):
        self.by_hand("company/decisions", "no-origin", "org-D1001")
        self.call("view", "--all")
        code, out, _ = self.call("check", "--all")
        self.assertEqual(code, 1)
        self.assertIn("no `origin`", out)

    def test_a_successor_named_by_a_drawn_id_of_another_entity_links_to_its_file(self):
        self.by_hand(f"{self.DEPARTMENT}/decisions", "newer", "alpha-D2002", "2026-10-21", "origin: direction")
        self.write("company/decisions/older.md", "---\nid: org-D1001\ntitle: \"older\"\nstatus: superseded\n"
                   "date: 2026-10-20\norigin: direction\nsuperseded_by: alpha-D2002\n---\n\n## Decision\n\nx\n")
        config = yaml.safe_load(self.config.read_text(encoding="utf-8"))
        config["closed_rows_in_view"] = True
        self.config.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
        self.assertEqual(self.call("view", "--all")[0], 0)
        self.assertIn("zastąpiona przez [alpha-D2002](../../departments/ALPHA/decisions/newer.md)",
                      self.read(self.COMPANY_VIEW))
        code, out, err = self.call("check", "--all")
        self.assertEqual(code, 0, out + err)

    def test_the_sequential_scheme_keeps_the_next_number(self):
        config = yaml.safe_load(self.config.read_text(encoding="utf-8"))
        config.pop("id_scheme")
        self.config.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
        self.by_hand("company/decisions", "drawn", "org-D4821", "2026-10-20", "origin: direction")
        self.by_hand("company/decisions", "numbered", "D7", "2026-10-20", "origin: direction")
        self.call("view", "--all")
        code, out, err = self.new(self.COMPANY_VIEW, "Kolejna")
        self.assertEqual(code, 0, err)
        self.assertEqual(out.splitlines()[1].split(" written")[0], "D8")  # a drawn org-D4821 is no D4821 of the series

    def test_the_copies_of_the_drawn_shape_keep_to_it(self):
        """Tools that read a decision's id without importing this module carry the drawn shape as a copy; a copy that
        drifts would read a different set of ids than `new` writes."""
        self.assertTrue(decisions.DRAWN_DECISION_SHAPE.startswith(decisions.ENTITY_PREFIX_SHAPE + "-"))
        copies = ("tools/decisions/registers.py", "tools/tasks/checks.py",
                  "tools/sync-git/config.yaml")
        for rel in (r for r in copies if (REPO / r).exists()):  # the copies this version carries
            self.assertIn(decisions.DRAWN_DECISION_SHAPE, (REPO / rel).read_text(encoding="utf-8"), rel)


if __name__ == "__main__":
    unittest.main()
