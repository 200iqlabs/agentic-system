"""Tests for lint.py — run with `tools/py -m unittest tools/context-lint/test_lint.py`.

Aimed at the checks whose input is text written by hand — #21, #22, #23 and #25 — where
the shape an author happens to use decides whether the check sees anything at all: three
list markers, a table with a header row, a heading quoted inside a fence, a header broken
halfway through an edit, an interpreter named in a sentence rather than started in a
command. A shape a check does not recognise fails in silence, and silence reads exactly
like a clean file. #28 and #29 are here for what each must never get wrong unnoticed: a
value repeated in a finding, an exemption honoured without its reason. #31 is here for
what counts as empty, where a declaration comes from — a department's implicit `projects/`
never being one — and the same bargain over its exemptions; #32 for what counts as a tool,
as a mention and as delivery by a registry, both ways a miss reads as a clean folder;
`generated_regions` for which
lines of a board are its hand-written part; #5 for which `inbox/` it reports, since an
empty one and one put down in the archive look alike to a walk. Departments, the layout and the whole-run
behaviour are covered end to end in tools/tasks/test_layout.py.
"""

import datetime
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lint  # noqa: E402


def entries(text: str) -> list[tuple[int, str]]:
    return list(lint.catalog_entries(textwrap.dedent(text).lstrip("\n")))


class RepoFixture(unittest.TestCase):
    """A throwaway repository root the module-level REPO_ROOT points at."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self.tmp.name)
        self._saved_root = lint.REPO_ROOT
        lint.REPO_ROOT = self.root

    def tearDown(self):
        lint.REPO_ROOT = self._saved_root
        self.tmp.cleanup()

    def write(self, relpath: str, text: str) -> str:
        path = os.path.join(self.root, *relpath.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(textwrap.dedent(text).lstrip("\n"))
        return path


class RelTest(unittest.TestCase):
    """How a finding names a file: relative to the repository root, and as it stands when no
    relative path exists."""

    @unittest.skipUnless(os.name == "nt", "only Windows has paths with no relative path between them")
    def test_a_path_on_another_drive_stays_absolute(self):
        # A repository on a Dev Drive (D:) with the temporary folder on C: — the linter's own
        # files and a fixture root on two drives made five tests fail (2026-11-19).
        with mock.patch.object(lint, "REPO_ROOT", "C:\\repo"):
            self.assertEqual(lint.rel("Z:\\tools\\context-lint\\relink.py"),
                             "Z:/tools/context-lint/relink.py")
            self.assertEqual(lint.rel("C:\\repo\\dept\\status.md"), "dept/status.md")


# --- #36 a block "do uzgodnienia" ----------------------------------------------

class PendingAgreementTest(RepoFixture):
    HEAD = ("<!-- do-uzgodnienia: przebieg 20261106T061702Z-6fqj \u00b7 wersja 1: Alice "
            "2026-11-06 10:12 \u00b7 wersja 2: Bob 2026-11-05 17:40 -->")

    def setUp(self):
        super().setUp()
        self.config = {"scan_roots": [{"path": "context/projects"}]}

    def check(self) -> list[lint.Finding]:
        findings: list[lint.Finding] = []
        lint.check_pending_agreement(self.config, None, findings)
        return findings

    def test_well_formed_block_is_one_warn_naming_run_and_labels(self):
        self.write("context/projects/A/data/f.md", f"""
            # Title

            Intro.
            {self.HEAD}
            version one
            <!-- do-uzgodnienia: albo -->
            version two
            <!-- do-uzgodnienia: koniec -->
            """)
        [f] = self.check()
        self.assertEqual((f.level, f.check), ("WARN", "pending-agreement"))
        self.assertEqual(f.path, "context/projects/A/data/f.md")
        for part in ("linia 4", "20261106T061702Z-6fqj", "Alice 2026-11-06 10:12",
                     "Bob 2026-11-05 17:40"):
            self.assertIn(part, f.message)

    def test_inline_mentions_are_not_reported(self):
        self.write("context/projects/A/data/f.md", """
            # Format

            A block opens with `<!-- do-uzgodnienia: przebieg X -->` and ends with
            <!-- do-uzgodnienia: koniec --> in prose; see <!-- do-uzgodnienia: przebieg Y -->.
            """)
        self.assertEqual(self.check(), [])

    def test_unclosed_block_is_its_own_warn(self):
        self.write("context/projects/A/data/f.md", f"# T\n\n{self.HEAD}\nonly one version\n")
        [f] = self.check()
        self.assertEqual(f.level, "WARN")
        self.assertIn("bez zamkni", f.message)

    def test_non_markdown_file_is_ignored(self):
        self.write("context/projects/A/data/f.txt", f"{self.HEAD}\na\n"
                   "<!-- do-uzgodnienia: albo -->\nb\n<!-- do-uzgodnienia: koniec -->\n")
        self.assertEqual(self.check(), [])

    def test_two_blocks_are_two_warns(self):
        block = (f"{self.HEAD}\na\n<!-- do-uzgodnienia: albo -->\nb\n"
                 "<!-- do-uzgodnienia: koniec -->\n")
        self.write("context/projects/A/data/f.md", f"# T\n\n{block}\n{block}")
        self.assertEqual(len(self.check()), 2)


# --- #1 a folder with its own index, inside a nested entity -----------------------

class SelfIndexedFolderOfNestedEntityTest(RepoFixture):
    """A folder that keeps its own `_index.md` is catalogued by the entity it lies in. A
    department's projects are entities of their own, so the department's catalog is never
    asked about the indexed folders inside them (22 false ERRORs after the move)."""

    def tearDown(self):
        lint.NESTED_ENTITY_ROOTS.clear()
        super().tearDown()

    def run_catalog(self, entity: str) -> list:
        cfg = {"catalog_exclude_dirs": [], "structural_files": [], "self_index_marker": "_index.md"}
        findings: list[lint.Finding] = []
        lint.check_catalog(os.path.join(self.root, *entity.split("/")), cfg, findings)
        return [(f.check, f.path) for f in findings]

    def test_projects_indexed_folder_is_not_the_departments(self):
        self.write("departments/SALES/catalog.md", "# SALES\n")
        self.write("departments/SALES/projects/FAIR/catalog.md", "# FAIR\n- `research/` — runs\n")
        self.write("departments/SALES/projects/FAIR/research/_index.md", "# runs\n")
        lint.NESTED_ENTITY_ROOTS.add(os.path.join(self.root, "departments", "SALES", "projects", "FAIR"))
        self.assertEqual(self.run_catalog("departments/SALES"), [])
        self.assertEqual(self.run_catalog("departments/SALES/projects/FAIR"), [])

    def test_departments_own_indexed_folder_still_counts(self):
        self.write("departments/SALES/catalog.md", "# SALES\n")
        self.write("departments/SALES/data/runs/_index.md", "# runs\n")
        self.assertEqual(self.run_catalog("departments/SALES"),
                         [("catalog", "departments/SALES/data/runs")])

# --- #21 catalog entries ------------------------------------------------------

class CatalogEntriesTest(unittest.TestCase):
    """What counts as one entry, and on which line it starts."""

    def test_every_list_marker_opens_an_entry(self):
        for marker in "-*+":
            with self.subTest(marker=marker):
                self.assertEqual(entries(f"{marker} `offer.md` — what it is\n"),
                                 [(1, f"{marker} `offer.md` — what it is")])

    def test_link_and_bold_filename_under_every_marker(self):
        for marker in "-*+":
            with self.subTest(marker=marker):
                text = (f"{marker} [scope](data/scope.md) — the agreed scope\n"
                        f"{marker} **offer_truth.md** — what was promised\n"
                        f"{marker} **raw/** — exports, by folder\n")
                self.assertEqual([n for n, _ in entries(text)], [1, 2, 3])

    def test_prose_bullet_is_not_an_entry(self):
        text = """
            - a sentence around the list, naming no file
            * **Important:** read the board first
            + **Note** on conventions
            """
        self.assertEqual(entries(text), [])

    def test_thematic_break_is_not_an_entry(self):
        self.assertEqual(entries("* * *\n- - -\n"), [])

    def test_wrapped_continuation_is_folded_into_its_entry(self):
        for marker in "-*+":
            with self.subTest(marker=marker):
                text = (f"{marker} `offer.md` — first line\n"
                        "  continues here\n"
                        "\tand here\n")
                self.assertEqual(entries(text),
                                 [(1, f"{marker} `offer.md` — first line continues here and here")])

    def test_nested_bullet_is_its_own_entry_whatever_its_marker(self):
        text = """
            - `group/` — eleven short entries follow
              - `a.md` — nested dash
              * `b.md` — nested star
              + `c.md` — nested plus
            """
        self.assertEqual(entries(text), [
            (1, "- `group/` — eleven short entries follow"),
            (2, "- `a.md` — nested dash"),
            (3, "* `b.md` — nested star"),
            (4, "+ `c.md` — nested plus"),
        ])

    def test_nested_ordered_item_stops_the_fold(self):
        text = """
            - `howto.md` — the procedure
              1. first step
              2) second step
            """
        self.assertEqual(entries(text), [(1, "- `howto.md` — the procedure")])

    def test_blank_line_ends_the_entry(self):
        text = """
            - `offer.md` — first paragraph

              second paragraph of the same item
            """
        self.assertEqual(entries(text), [(1, "- `offer.md` — first paragraph")])

    def test_table_header_and_separator_are_not_entries(self):
        text = """
            | Topic | File |
            |---|---|
            | pricing | `offer.md` |
            | scope | `scope.md` |
            """
        self.assertEqual(entries(text), [
            (3, "| pricing | `offer.md` |"),
            (4, "| scope | `scope.md` |"),
        ])

    def test_aligned_separator_marks_a_header_too(self):
        text = """
            | Question | Where |
            | :--- | ---: |
            | what we sell | `offer.md` |
            """
        self.assertEqual(entries(text), [(3, "| what we sell | `offer.md` |")])

    def test_each_table_skips_its_own_header(self):
        text = """
            ## Data

            | Topic | File |
            |---|---|
            | pricing | `offer.md` |

            ## Deliverables

            | For whom | File |
            |---|---|
            | client | `proposal.md` |
            """
        self.assertEqual([n for n, _ in entries(text)], [5, 11])

    def test_rows_without_a_separator_are_still_measured(self):
        text = """
            | pricing | `offer.md` |
            | scope | `scope.md` |
            """
        self.assertEqual([n for n, _ in entries(text)], [1, 2])

    def test_row_of_empty_cells_does_not_turn_the_row_above_into_a_header(self):
        for below in ("| | |", "| | --- |", "| --- | |", "||---|", "|---||"):
            with self.subTest(below=below):
                text = f"| pricing | `offer.md` |\n{below}\n"
                self.assertIn((1, "| pricing | `offer.md` |"), entries(text))

    def test_separator_without_outer_pipes_on_the_last_cell(self):
        text = "| Topic | File\n|---|---\n| pricing | `offer.md`\n"
        self.assertEqual(entries(text), [(3, "| pricing | `offer.md`")])

    def test_indented_table_is_read_like_any_other(self):
        text = """
            - `tables/` — grouped
              | Topic | File |
              |---|---|
              | pricing | `offer.md` |
            """
        self.assertEqual([n for n, _ in entries(text)], [1, 4])


class CatalogRowLengthTest(RepoFixture):
    """What check #21 reports for a catalog on disk."""

    LIMIT = 60

    def setUp(self):
        super().setUp()
        self.entity = os.path.join(self.root, "context", "projects", "ALPHA")
        self.cfg = {"thresholds": {"catalog_row_max_chars": self.LIMIT}}

    def catalog(self, text: str) -> list[lint.Finding]:
        self.write("context/projects/ALPHA/catalog.md", text)
        findings: list[lint.Finding] = []
        lint.check_catalog_row_length(self.entity, self.cfg, findings)
        return findings

    def test_finding_names_the_line_the_entry_starts_on(self):
        long_tail = "x" * self.LIMIT
        findings = self.catalog(f"""
            # Catalog

            - `short.md` — fine
            - `long.md` — starts here
              {long_tail}
            """)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].path, "context/projects/ALPHA/catalog.md")
        self.assertTrue(findings[0].message.startswith("line 4: "), findings[0].message)
        self.assertIn(f"(>{self.LIMIT})", findings[0].message)

    def test_star_and_plus_entries_are_measured(self):
        long = "y" * self.LIMIT
        findings = self.catalog(f"""
            * `a.md` — {long}
            + `b.md` — {long}
            """)
        self.assertEqual([f.message.split(":", 1)[0] for f in findings], ["line 1", "line 2"])

    def test_long_table_header_is_not_an_entry(self):
        header = "Question this file answers, spelled out at length " * 2
        findings = self.catalog(f"""
            | {header} | File |
            |---|---|
            | pricing | `offer.md` |
            """)
        self.assertEqual(findings, [])

    def test_long_table_row_is_reported_with_its_line(self):
        findings = self.catalog(f"""
            | Topic | File |
            |---|---|
            | {"z" * self.LIMIT} | `offer.md` |
            """)
        self.assertEqual(len(findings), 1)
        self.assertTrue(findings[0].message.startswith("line 3: "), findings[0].message)

    def test_findings_are_capped_and_the_tail_summed_up(self):
        cap = lint.ROW_LENGTH_FINDINGS_PER_FILE
        body = "".join(f"- `f{i}.md` — {'w' * self.LIMIT}\n" for i in range(cap + 2))
        findings = self.catalog(body)
        self.assertEqual(len(findings), cap + 1)
        self.assertTrue(findings[-1].message.startswith("(+2 more entries"), findings[-1].message)

    def test_exclusion_with_a_reason_skips_the_entity(self):
        self.cfg["catalog_row_length_exclude"] = {"ALPHA": "research dumps, one file per run"}
        self.assertEqual(self.catalog(f"- `a.md` — {'v' * self.LIMIT}\n"), [])

    def test_exclusion_without_a_reason_is_reported_and_checked_anyway(self):
        self.cfg["catalog_row_length_exclude"] = {"ALPHA": "  "}
        findings = self.catalog(f"- `a.md` — {'v' * self.LIMIT}\n")
        self.assertEqual([f.path for f in findings],
                         ["context/projects/ALPHA", "context/projects/ALPHA/catalog.md"])
        self.assertIn("no reason", findings[0].message)


# --- #22 change history inside an index -----------------------------------------

class IndexLogTest(RepoFixture):
    """A heading counts only where Markdown would render it as one."""

    CONFIG = {"scan_roots": [{"path": "context/projects"}]}

    def index(self, text: str, scope: str | None = None,
              path: str = "context/projects/_index.md") -> list[lint.Finding]:
        self.write(path, text)
        findings: list[lint.Finding] = []
        scope_abs = os.path.abspath(os.path.join(self.root, scope)) if scope else None
        lint.check_index_log(self.CONFIG, scope_abs, findings)
        return findings

    def assertReported(self, text: str):
        findings = self.index(text)
        self.assertEqual([(f.level, f.check) for f in findings], [("ERROR", "index-log")])

    def assertSilent(self, text: str):
        self.assertEqual(self.index(text), [])

    def test_log_heading_is_an_error(self):
        self.assertReported("""
            # Projects

            | Project | Status |
            |---|---|

            ## Recent Changes
            - 2026-09-01 added ALPHA
            """)

    def test_heading_variants_that_are_still_the_same_heading(self):
        for heading in ("## Historia zmian", "### Changelog:", "## Change log ##",
                        "   ## Ostatnie zmiany"):
            with self.subTest(heading=heading):
                self.assertReported(f"# Index\n\n{heading}\n- entry\n")

    def test_heading_in_a_backtick_fence_is_an_example(self):
        self.assertSilent("""
            # Index

            ```markdown
            ## Changelog
            ```
            """)

    def test_heading_in_a_tilde_fence_is_an_example(self):
        self.assertSilent("""
            ~~~
            ## Recent Changes
            ~~~
            """)

    def test_shorter_inner_fence_does_not_close_a_longer_one(self):
        self.assertSilent("""
            ````markdown
            ```
            ## Changelog
            ```
            ````
            """)

    def test_fence_of_the_other_character_does_not_close(self):
        self.assertSilent("""
            ```
            ~~~
            ## Changelog
            ```
            """)

    def test_fence_with_an_info_string_does_not_close(self):
        self.assertSilent("""
            ```
            ```python
            ## Changelog
            ```
            """)

    def test_heading_after_a_closed_fence_is_reported(self):
        self.assertReported("""
            ```
            ## Changelog
            ```

            ## Changelog
            """)

    def test_sentence_with_inline_code_does_not_open_a_fence(self):
        self.assertReported("""
            ``` `## Recent Changes` is what an index must not carry
            ## Recent Changes
            """)

    def test_indented_code_is_not_a_heading(self):
        # The unindented first line keeps the fixture's dedent off the block under test.
        self.assertSilent("# Index\n\n    ## Changelog\n")
        self.assertSilent("# Index\n\n\t## Changelog\n")

    def test_seven_hashes_are_a_paragraph(self):
        self.assertSilent("####### Changelog\n")

    def test_hashtag_is_not_a_heading(self):
        self.assertSilent("#changelog\n")

    def test_heading_matched_whole_not_as_a_substring(self):
        self.assertSilent("## change-orders/\n\n## Decision log archive\n\n## Changelog of suppliers\n")

    def test_one_finding_per_file(self):
        self.assertReported("## Changelog\n- a\n\n## Recent Changes\n- b\n")

    def test_changelog_file_beside_the_index_is_not_checked(self):
        self.write("context/projects/_changelog.md", "## Changelog\n- 2026-09-01\n")
        self.assertSilent("# Projects\n")

    def test_scoped_run_sees_the_index_above_it(self):
        self.write("context/projects/ALPHA/status.md", "# ALPHA\n")
        findings = self.index("## Changelog\n", scope="context/projects/ALPHA")
        self.assertEqual([f.path for f in findings], ["context/projects/_index.md"])

    def test_scoped_run_ignores_a_sibling_sharing_a_prefix(self):
        self.write("context/projects/ALPHA/_index.md", "# ALPHA\n")
        findings = self.index("## Changelog\n", scope="context/projects/ALPHA",
                              path="context/projects/ALPHA-OLD/_index.md")
        self.assertEqual(findings, [])


# --- #10 a task header that does not parse ---------------------------------------

class TaskHeaderParseTest(RepoFixture):
    """One header that cannot be read is one finding, never the end of the run."""

    TCFG = {"required_fields": ["id", "title", "owner", "status", "priority", "created"],
            "id_prefix": "TST", "owners": ["alice"], "statuses": ["todo", "open", "blocked", "done"],
            "priorities": ["urgent", "high", "normal", "low"], "forbidden_fields": {}}

    def test_unquoted_impossible_date_is_a_finding_not_a_traceback(self):
        path = self.write("context/projects/ALPHA/tasks/bad.md", """
            ---
            id: TST-1
            title: "Bad date"
            owner: alice
            status: todo
            priority: normal
            created: 2026-02-30
            ---

            Body.
            """)
        findings: list[lint.Finding] = []
        lint.validate_task_file(path, self.TCFG, datetime.date(2026, 9, 29), findings)
        self.assertEqual([(f.level, f.check, f.path, f.message) for f in findings],
                         [("ERROR", "task-header", "context/projects/ALPHA/tasks/bad.md",
                           "`created: 2026-02-30` is not a date in the calendar")])

    def header(self, task_id: str) -> list[str]:
        path = self.write("context/projects/ALPHA/tasks/t.md", f"""
            ---
            id: {task_id}
            title: "T"
            owner: alice
            status: todo
            priority: normal
            created: 2026-09-01
            ---
            """)
        findings: list[lint.Finding] = []
        lint.validate_task_file(path, self.TCFG, datetime.date(2026, 9, 29), findings)
        return [f.message for f in findings]

    def test_both_shapes_of_an_identifier_are_valid_whatever_the_scheme(self):
        """D943: `<id_prefix>-<number>` and `<entity prefix>-NNNN` are both read, always."""
        for task_id in ("TST-1", "org-4821", "example-department-1307"):
            self.assertEqual(self.header(task_id), [], task_id)
        for task_id in ("XYZ-1", "org-48", "org-48210", "Org-4821", "org-sales-48-1234"):
            self.assertEqual(len(self.header(task_id)), 1, task_id)
            self.assertIn("does not match `TST-<number>` or `<entity prefix>-NNNN`", self.header(task_id)[0])


# --- a task contract the tools cannot use -----------------------------------------

class TaskContractTest(RepoFixture):
    """The contract is read through task_header.load_contract, as every tool reads it. One it
    refuses — a key in a shape the tools do not know, a field validator that will not load or
    that fails — is one ERROR `task-contract` in the run, never a traceback, and never one per
    task; the checks that read the contract (#10-#12, #14, #15) are left out of the run, as for a
    contract that cannot be read."""

    CONTRACT = textwrap.dedent("""\
        required_fields: [id, title, owner, status, priority, created]
        id_prefix: TST
        owners: [alice, bob]
        statuses: [todo, open, blocked, done]
        priorities: [urgent, high, normal, low]
        forbidden_fields: {}
        live_statuses: [todo, open, blocked]
        registry_path: context/tasks
        entity_dir_name: tasks
        archive_dir: _archive
        entity_roots: [context/projects]
        """)
    VALIDATOR = textwrap.dedent("""\
        field_validators:
          remind: {module: tools/acme/remind.py, function: remind_errors, settings: reminders}
        reminders: {lead_days: 3}
        """)

    def setUp(self):
        super().setUp()
        self.write("context/projects/ALPHA/status.md", "# Status\n")
        self.write("context/tasks/_index.md", "# Tasks\n")
        self.config_path = self.write("config.yaml", """
            scan_roots: []
            task_registry:
              schema: tools/tasks/schema.yaml
            """)

    def task(self, name: str, **fields) -> None:
        values = {"id": "TST-1", "title": '"T"', "owner": "alice", "status": "open", "priority": "normal",
                  "created": "2026-11-02", **fields}
        self.write(f"context/tasks/{name}.md",
                   "---\n" + "".join(f"{k}: {v}\n" for k, v in values.items()) + "---\n\nBody.\n")

    def run_lint(self, contract: str) -> tuple[dict, list[lint.Finding]]:
        self.write("tools/tasks/schema.yaml", contract)
        with mock.patch("sys.stderr"):
            config = lint.load_config(self.config_path)
        return config, lint.run(config, None, datetime.date(2026, 11, 2), self.config_path)

    def contract_errors(self, findings) -> list[lint.Finding]:
        return [f for f in findings if f.check == "task-contract"]

    def test_a_key_in_an_unknown_shape_is_one_error_and_the_registry_checks_are_skipped(self):
        self.task("bad", status="waiting")
        config, findings = self.run_lint(self.CONTRACT + "repeats: [weekly]\n")
        self.assertIsNone(config["task_registry"])
        errors = self.contract_errors(findings)
        self.assertEqual([(f.level, f.path) for f in errors], [("ERROR", "tools/tasks/schema.yaml")])
        self.assertIn("`repeats`: `weekly` is not one of", errors[0].message)
        self.assertEqual([f for f in findings if f.check == "task-header"], [],
                         "the header check reads the contract, so it did not run")

    def test_without_the_new_keys_the_run_is_as_before(self):
        self.task("bad", status="waiting")
        config, findings = self.run_lint(self.CONTRACT)
        self.assertEqual(self.contract_errors(findings), [])
        self.assertEqual([f.message for f in findings if f.check == "task-header"],
                         ["`status: waiting` is not one of ['todo', 'open', 'blocked', 'done']"])

    def test_a_validator_that_will_not_load_is_one_error_with_no_task_carrying_its_field(self):
        """Forced at the start of the run: the generator imports a validator only at the first
        header it judges, and a repository whose tasks do not carry the field would never show it."""
        self.task("plain")
        config, findings = self.run_lint(self.CONTRACT + self.VALIDATOR)
        errors = self.contract_errors(findings)
        self.assertEqual(len(errors), 1, findings)
        self.assertIn("tools/acme/remind.py", errors[0].message)
        self.assertIn("remind", errors[0].message)

    def test_a_validator_failing_on_every_task_is_still_one_error(self):
        self.write("tools/acme/remind.py", "def remind_errors(value, settings):\n    raise ValueError('no')\n")
        self.task("one", remind="2026-11-05")
        self.task("two", id="TST-2", remind="2026-11-06")
        config, findings = self.run_lint(self.CONTRACT + self.VALIDATOR)
        errors = self.contract_errors(findings)
        self.assertEqual(len(errors), 1, findings)
        self.assertIn("`remind_errors`", errors[0].message)
        self.assertIn("ValueError: no", errors[0].message)

    def test_a_message_of_the_validator_is_a_problem_of_the_field(self):
        self.write("tools/acme/remind.py",
                   "def remind_errors(value, settings):\n    return [] if str(value)[:4].isdigit() else ['not a date']\n")
        self.task("one", remind="tomorrow")
        self.task("two", id="TST-2")
        config, findings = self.run_lint(self.CONTRACT + self.VALIDATOR)
        self.assertEqual(self.contract_errors(findings), [])
        self.assertEqual([(f.path, f.message) for f in findings if f.check == "task-header"],
                         [("context/tasks/one.md", "`remind`: not a date")])


# --- #15 the repository can hand out its own identifiers ----------------------

class IdPrefixTest(RepoFixture):
    """Under `sequential` the template's REPO is the gap; under `entity-random` the company's prefix."""

    def tcfg(self, **over) -> dict:
        return {"id_prefix": "REPO", "company": "company", "schema": "tools/tasks/schema.yaml",
                "registry_path": "registry/tasks", "entity_dir_name": "tasks", **over}

    def check(self, tcfg: dict) -> list[str]:
        findings: list[lint.Finding] = []
        lint.check_id_prefix(tcfg, findings)
        return [f.message for f in findings if f.check == "task-id"]

    def test_sequential_with_the_template_prefix_is_an_error(self):
        self.assertEqual(len(self.check(self.tcfg())), 1)
        self.assertEqual(self.check(self.tcfg(id_prefix="ACME")), [])

    def test_entity_random_needs_the_companys_prefix_not_an_id_prefix(self):
        self.write("company/status.md", "# Firma\n")
        found = self.check(self.tcfg(id_scheme="entity-random"))
        self.assertEqual(len(found), 1)
        self.assertIn("company/company.yaml", found[0])
        self.write("company/company.yaml", "prefix: org\n")
        self.assertEqual(self.check(self.tcfg(id_scheme="entity-random")), [])


# --- #23 the shape of a confirmation trace -------------------------------------

class VerifiedShapeTest(RepoFixture):
    """The field's shape is checked; its absence never is."""

    def setUp(self):
        super().setUp()
        self.config = {
            "scan_roots": [{"path": "context/projects"}],
            "verified_scope": {"dirs": ["data", "deliverables"]},
        }

    def check(self, scope: str | None = None) -> list[lint.Finding]:
        findings: list[lint.Finding] = []
        scope_abs = os.path.abspath(os.path.join(self.root, scope)) if scope else None
        lint.check_verified_shape(self.config, scope_abs, findings)
        return findings

    def messages(self, header: str, path: str = "context/projects/ALPHA/data/fact.md") -> list[str]:
        self.write(path, f"---\n{textwrap.dedent(header).strip()}\n---\n\nBody.\n")
        findings = self.check()
        for f in findings:
            self.assertEqual((f.level, f.check), ("ERROR", "verified-shape"))
        return [f.message for f in findings]

    def test_unconfigured_check_is_silent(self):
        del self.config["verified_scope"]
        self.assertEqual(self.messages("verified: nonsense"), [])

    def test_absent_field_is_silent(self):
        self.assertEqual(self.messages("title: A fact"), [])

    def test_empty_list_is_silent(self):
        self.assertEqual(self.messages("verified: []"), [])

    def test_well_formed_entries_pass(self):
        self.assertEqual(self.messages("""
            verified:
              - by: human:alice
                at: 2026-03-04T11:20:00+01:00
              - by: process:nightly-sync
                at: 2026-03-05T02:00:00Z
              - by: anthropic/claude-opus-5-5
                at: "2026-03-06T09:00:00+00:00"
            """), [])

    def test_single_entry_as_a_bare_mapping_is_one_entry(self):
        self.assertEqual(self.messages("""
            verified:
              by: human:alice
              at: 2026-03-04T11:20:00+01:00
            """), [])

    def test_entry_without_by(self):
        [msg] = self.messages("""
            verified:
              - at: 2026-03-04T11:20:00+01:00
            """)
        self.assertIn("no `by`", msg)

    def test_actor_without_a_kind(self):
        [msg] = self.messages("""
            verified:
              - by: alice
                at: 2026-03-04T11:20:00+01:00
            """)
        self.assertIn("no recognised kind", msg)

    def test_entry_without_at(self):
        [msg] = self.messages("""
            verified:
              - by: human:alice
            """)
        self.assertIn("no `at`", msg)

    def test_malformed_times(self):
        cases = {
            "2026-03-04": "a date with no time or offset",
            "2026-03-04T11:20:00": "no UTC offset",
            "15.09.2026": "not ISO 8601",
            '"2026-03-04T11:20:00"': "no UTC offset",
        }
        for at, why in cases.items():
            with self.subTest(at=at):
                [msg] = self.messages(f"verified:\n  - by: human:alice\n    at: {at}\n")
                self.assertIn(why, msg)

    def test_every_problem_of_an_entry_is_reported(self):
        msgs = self.messages("""
            verified:
              - by: alice
                at: 15.09.2026
            """)
        self.assertEqual(len(msgs), 2)

    def test_entry_that_is_not_a_mapping(self):
        [msg] = self.messages("""
            verified:
              - human:alice
            """)
        self.assertIn("not a mapping", msg)

    def test_scalar_field(self):
        [msg] = self.messages("verified: yes")
        self.assertIn("neither a list of entries nor a single entry", msg)

    def test_header_that_does_not_parse_but_carries_the_key(self):
        headers = {
            "unterminated list": "verified:\n  - by: human:alice\n    at: [2026-03-04",
            "flow mapping": "{verified: [by: human:alice",
            "quoted key": "\"verified\": [\ntitle: x",
            "key after a broken line": "title: [oops\nverified:\n  - by: human:alice",
        }
        for label, header in headers.items():
            with self.subTest(label):
                [msg] = self.messages(header)
                self.assertIn("does not parse", msg)

    def test_header_that_does_not_parse_without_the_key_is_silent(self):
        self.assertEqual(self.messages("title: [oops"), [])

    def test_header_opened_and_never_closed_is_read_as_a_broken_header(self):
        self.write("context/projects/ALPHA/data/fact.md",
                   "---\nverified:\n  - by: human:alice\n\nBody with no closing fence.\n")
        [finding] = self.check()
        self.assertIn("does not parse", finding.message)

    def test_put_down_material_is_out_of_scope(self):
        for put_down in lint.VERIFIED_PUT_DOWN_DIRS:
            with self.subTest(put_down):
                path = f"context/projects/ALPHA/{put_down}/2026/data/old.md"
                self.assertEqual(self.messages("verified: yes", path=path), [])
                os.remove(os.path.join(self.root, *path.split("/")))

    def test_filename_never_decides_scope(self):
        self.assertEqual(self.messages("verified: yes", path="context/projects/ALPHA/notes/data.md"), [])

    def test_nested_data_directory_is_in_scope(self):
        path = "context/projects/ALPHA/ENGAGEMENT/deliverables/proposal.md"
        self.assertEqual(len(self.messages("verified: yes", path=path)), 1)

    def test_exclusion_with_a_reason_skips_the_subtree(self):
        self.config["verified_scope"]["exclude"] = {"context/projects/ALPHA/data": "machine run records"}
        self.assertEqual(self.messages("verified: yes"), [])

    def test_exclusion_without_a_reason_is_reported_and_checked_anyway(self):
        self.config["verified_scope"]["exclude"] = {"context/projects/ALPHA/data": ""}
        self.write("context/projects/ALPHA/data/fact.md", "---\nverified: yes\n---\n")
        findings = self.check()
        self.assertEqual(sorted((f.level, f.path) for f in findings), [
            ("ERROR", "context/projects/ALPHA/data/fact.md"),
            ("WARN", "context/projects/ALPHA/data"),
        ])

    def test_scoped_run_reports_only_inside_its_scope(self):
        self.write("context/projects/ALPHA/data/fact.md", "---\nverified: yes\n---\n")
        self.write("context/projects/BETA/data/fact.md", "---\nverified: yes\n---\n")
        self.assertEqual([f.path for f in self.check(scope="context/projects/BETA")],
                         ["context/projects/BETA/data/fact.md"])

    def test_a_file_a_pattern_names_is_checked_outside_the_scanned_trees(self):
        # A label record outside the scanned roots lies under no scanned root and
        # in no data/ directory: only the pattern brings it in.
        self.config["verified_scope"]["files"] = ["reviews/checkers/**/LABELS.md"]
        path = "reviews/checkers/first-checker/run-2026-10-11/LABELS.md"
        self.assertEqual(len(self.messages("verified: yes", path=path)), 1)

    def test_a_file_a_pattern_names_is_checked_inside_a_scanned_tree(self):
        self.config["verified_scope"]["files"] = ["context/projects/*/reviews/checkers/**/LABELS.md"]
        path = "context/projects/ALPHA/reviews/checkers/loss/LABELS.md"
        self.assertEqual(len(self.messages("verified: yes", path=path)), 1)
        self.assertEqual(self.messages("""
            verified:
              - by: human:alice
                at: 2026-03-04T11:20:00+01:00
            """, path=path), [])

    def test_a_pattern_takes_in_the_file_it_names_and_nothing_beside_it(self):
        self.config["verified_scope"]["files"] = ["reviews/checkers/**/LABELS.md"]
        self.assertEqual(self.messages("verified: yes", path="reviews/checkers/first-checker/README.md"), [])
        self.assertEqual(self.messages("verified: yes", path="reviews/LABELS.md"), [])

    def test_put_down_material_outranks_a_pattern(self):
        self.config["verified_scope"]["files"] = ["reviews/checkers/**/LABELS.md"]
        path = "reviews/checkers/first-checker/archive/LABELS.md"
        self.assertEqual(self.messages("verified: yes", path=path), [])

    def test_patterns_alone_switch_the_check_on(self):
        self.config["verified_scope"] = {"files": ["reviews/checkers/**/LABELS.md"]}
        self.assertEqual(self.messages("verified: yes"), [])
        path = "reviews/checkers/first-checker/LABELS.md"
        self.assertEqual(len(self.messages("verified: yes", path=path)), 1)

    def test_a_file_both_routes_reach_is_reported_once(self):
        self.config["verified_scope"]["files"] = ["context/projects/*/data/**/*.md"]
        self.assertEqual(len(self.messages("verified: yes")), 1)


# --- #25 the interpreter started by name ----------------------------------------

class InterpreterCallsTest(unittest.TestCase):
    """Which lines start Python by name, and which only mention it."""

    HITS = [
        "python tools/x.py",
        "python3 -m unittest",
        'python -c "print(1)"',
        "cd a && python3 b.py",
        "`python3 tools/events/append.py`",
        '"command": "python3 tools/x.py"',
        "py -3 tools/x.py",
        "python.exe tools/x.py",
        "python -u script.py",
        "result=$(python3 -c 'import sys')",
        "PYTHONUTF8=1 python x.py",
        r'"command": "cd \"$CLAUDE_PROJECT_DIR\" && python3 tools/x.py"',
        r'"command": "python3 \"$CLAUDE_PROJECT_DIR/tools/x.py\""',
        'python3 "$ROOT/tools/x.py" --flag',
        "python3 <<'EOF'",
        "ls | python3 -c 'import sys'",
        "| run the tests | `python3 -m unittest tools/x.py` |",
        "python3.12 -m venv .venv",
        "py -m pip install pyyaml",
        "py.exe -3 tools/x.py",
    ]

    MISSES = [
        "A script is started through `tools/py`, never by the name `python` or `python3`.",
        "Python is the language here; Python 3.10 or newer.",
        "pythonw tools/x.py",
        "pyw tools/x.py",
        "#!/usr/bin/env python3",
        "#!/usr/bin/env python3 -u",
        "tools/py tools/x.py",
        "tools/py -m unittest tools/x.py",
        "sh tools/py tools/x.py",
        r"tools\py tools/x.py",
        "ipython -i x.py",
        "cpython x.py",
        "mypython x.py",
        "pip install python-dotenv",
        "PYTHONPATH=src tools/py x.py",
        "export PYTHONUTF8=1",
        "the order is `python3` → `python` → `py -3`, first one that runs",
        "command -v python3 >/dev/null 2>&1",
        "a .py file, or several py files",
        "python and python3 differ between stations",
        "/usr/bin/python3 tools/x.py",
    ]

    def test_every_hit_is_found(self):
        for line in self.HITS:
            with self.subTest(line=line):
                self.assertEqual(len(lint.interpreter_calls(line)), 1, line)

    def test_nothing_else_is_found(self):
        for line in self.MISSES:
            with self.subTest(line=line):
                self.assertEqual(lint.interpreter_calls(line), [], line)

    def test_the_match_names_the_interpreter_and_its_first_argument(self):
        [snippet] = lint.interpreter_calls("cd a && python3 tools/x.py --flag")
        self.assertEqual(snippet, "python3 tools/x.py")
        [snippet] = lint.interpreter_calls("py -3 tools/x.py")
        self.assertEqual(snippet, "py -3 tools/x.py")


class InterpreterByNameTest(RepoFixture):
    """What check #25 reports, and where it looks."""

    def setUp(self):
        super().setUp()
        self.config = {"interpreter_by_name": {
            "include": ["AGENTS.md", "skills/**", ".claude/commands/**",
                        ".claude/settings.json", "tools/hooks/**"],
            "exclude": [".claude/skills", "**/archive/**"],
        }}

    def check(self, scope: str | None = None,
              entities: list[str] | None = None) -> list[lint.Finding]:
        findings: list[lint.Finding] = []
        scope_abs = os.path.abspath(os.path.join(self.root, scope)) if scope else None
        ents = [os.path.join(self.root, *e.split("/")) for e in entities or []]
        lint.check_interpreter_by_name(self.config, scope_abs, ents, findings)
        return findings

    def test_invocation_in_an_included_file_is_an_error_naming_its_line(self):
        self.write("skills/alpha/SKILL.md", """
            # Alpha

            ```bash
            python3 tools/alpha/run.py --all
            ```
            """)
        [finding] = self.check()
        self.assertEqual((finding.level, finding.check, finding.path),
                         ("ERROR", "interpreter-by-name", "skills/alpha/SKILL.md"))
        self.assertTrue(finding.message.startswith("line 4: "), finding.message)
        self.assertIn("`python3 tools/alpha/run.py`", finding.message)
        self.assertIn("tools/py", finding.message)

    def test_hook_command_in_json_settings(self):
        self.write(".claude/settings.json",
                   '{"hooks": {"SessionStart": [{"hooks": [\n'
                   '  {"type": "command", "command": "python3 tools/rules/view.py"}\n'
                   ']}]}}\n')
        [finding] = self.check()
        self.assertEqual(finding.path, ".claude/settings.json")
        self.assertTrue(finding.message.startswith("line 2: "), finding.message)

    def test_hidden_directory_named_by_the_pattern_is_scanned(self):
        self.write(".claude/commands/lint.md", "Run `python tools/context-lint/lint.py`.\n")
        self.assertEqual([f.path for f in self.check()], [".claude/commands/lint.md"])

    def test_shell_hook_without_an_extension(self):
        self.write("tools/hooks/pre-commit", "#!/bin/sh\nexec python tools/tasks/regen.py\n")
        [finding] = self.check()
        self.assertEqual(finding.path, "tools/hooks/pre-commit")
        self.assertTrue(finding.message.startswith("line 2: "), finding.message)

    def test_clean_file_is_silent(self):
        self.write("AGENTS.md", """
            #!/usr/bin/env python3
            Start scripts with `tools/py tools/x.py`, never by the name `python` or `python3`.
            """)
        self.assertEqual(self.check(), [])

    def test_file_outside_the_included_paths_is_not_read(self):
        self.write("context/projects/ALPHA/data/notes.md", "python3 tools/x.py\n")
        self.write("README.md", "python3 tools/x.py\n")
        self.assertEqual(self.check(), [])

    def test_excluded_paths_are_skipped(self):
        self.write(".claude/skills/alpha/SKILL.md", "python3 tools/x.py\n")
        self.write("skills/alpha/archive/old.md", "python3 tools/x.py\n")
        self.config["interpreter_by_name"]["include"].append(".claude/skills/**")
        self.assertEqual(self.check(), [])

    def test_the_entry_point_itself_is_never_reported(self):
        body = 'if usable python3; then exec python3 "$@"; fi\n'
        self.write("tools/py", body)
        self.write("template/tools/py", body)
        self.config["interpreter_by_name"]["include"] += ["tools/**", "template/tools/**"]
        self.assertEqual(self.check(), [])

    def test_unconfigured_check_is_silent(self):
        self.write("AGENTS.md", "python3 tools/x.py\n")
        del self.config["interpreter_by_name"]
        self.assertEqual(self.check(), [])

    def test_a_file_matched_by_two_patterns_is_reported_once(self):
        self.write("skills/alpha/SKILL.md", "python3 tools/x.py\n")
        self.config["interpreter_by_name"]["include"].append("skills/*/SKILL.md")
        self.assertEqual(len(self.check()), 1)

    def test_single_star_stays_within_one_directory(self):
        self.write("departments/SALES/skills/a/SKILL.md", "python3 tools/x.py\n")
        self.write("departments/SALES/projects/P/skills/b/SKILL.md", "python3 tools/x.py\n")
        self.write("departments/SALES/AGENTS.md", "python3 tools/x.py\n")
        self.config["interpreter_by_name"]["include"] = [
            "departments/*/skills/**", "departments/*/AGENTS.md"]
        self.assertEqual(sorted(f.path for f in self.check()), [
            "departments/SALES/AGENTS.md",
            "departments/SALES/skills/a/SKILL.md",
        ])

    def test_entity_include_is_resolved_against_every_entity(self):
        self.write("departments/SALES/skills/a/SKILL.md", "python3 tools/x.py\n")
        self.write("departments/SALES/AGENTS.md", "python3 tools/x.py\n")
        self.write("departments/SALES/projects/EXPORT/AGENTS.md", "python3 tools/x.py\n")
        self.write("departments/SALES/data/notes.md", "python3 tools/x.py\n")
        self.config["interpreter_by_name"] = {"entity_include": ["skills/**", "AGENTS.md"]}
        found = self.check(entities=["departments/SALES", "departments/SALES/projects/EXPORT"])
        self.assertEqual(sorted(f.path for f in found), [
            "departments/SALES/AGENTS.md",
            "departments/SALES/projects/EXPORT/AGENTS.md",
            "departments/SALES/skills/a/SKILL.md",
        ])

    def test_scoped_run_reports_only_inside_its_scope(self):
        self.write("skills/alpha/SKILL.md", "python3 tools/x.py\n")
        self.write("skills/beta/SKILL.md", "python3 tools/x.py\n")
        self.assertEqual([f.path for f in self.check(scope="skills/beta")],
                         ["skills/beta/SKILL.md"])

    def test_findings_are_capped_and_the_remaining_lines_named(self):
        cap = lint.INTERPRETER_FINDINGS_PER_FILE
        self.write("skills/alpha/SKILL.md",
                   "".join(f"python3 tools/x{i}.py\n" for i in range(cap + 2)))
        findings = self.check()
        self.assertEqual(len(findings), cap + 1)
        tail = findings[-1].message
        self.assertTrue(tail.startswith("(+2 more lines"), tail)
        self.assertIn(f"{cap + 1}, {cap + 2}", tail)
        self.assertTrue(all(f.level == "ERROR" for f in findings))


# --- external checks started through the entry point ------------------------------

class ExternalChecksEntryPointTest(RepoFixture):
    """An external check declared as `[tools/py, script]` runs on the linter's own
    interpreter — no shell in between, so nothing depends on one being on PATH."""

    SCRIPT = """
        import sys
        print("WARN\\tprobe\\tsomewhere.md\\t" + sys.executable)
        """

    def run_checks(self, command) -> list[lint.Finding]:
        self.write("checks/probe.py", self.SCRIPT)
        config = {"external_checks": [{"label": "ext", "command": command}]}
        findings: list[lint.Finding] = []
        lint.run_external_checks(config, os.path.join(self.root, "config.yaml"), None, findings)
        return findings

    def assertRanOnTheLintersInterpreter(self, findings):
        self.assertEqual([(f.level, f.check, f.path) for f in findings],
                         [("WARN", "ext:probe", "somewhere.md")], findings)
        self.assertEqual(os.path.normcase(findings[0].message),
                         os.path.normcase(sys.executable))

    def test_entry_point_as_a_list(self):
        self.assertRanOnTheLintersInterpreter(self.run_checks(["tools/py", "checks/probe.py"]))

    def test_entry_point_as_a_string(self):
        self.assertRanOnTheLintersInterpreter(self.run_checks("tools/py checks/probe.py"))

    def test_only_the_exact_entry_point_is_replaced(self):
        # Anything else is started as written; here it does not exist, which is reported
        # as broken wiring rather than silently rerouted.
        findings = self.run_checks(["template/tools/py-missing", "checks/probe.py"])
        self.assertEqual([(f.level, f.check) for f in findings], [("ERROR", "ext:config")])


class ExternalChecksOrderTest(RepoFixture):
    """The checks run several at a time (EXTERNAL_WORKERS), and what they find is merged in
    the order the config declares them — never in the order they happened to finish."""

    def test_findings_follow_the_config_not_the_finish(self):
        # The first check is the slowest, and its finding still comes first; an entry that
        # names nothing to run keeps its place between the others.
        self.write("checks/slow.py", """
            import time
            time.sleep(0.5)
            print("WARN\\tprobe\\tslow.md\\tfirst")
            """)
        self.write("checks/fast.py", """
            print("WARN\\tprobe\\tfast.md\\tsecond")
            """)
        config = {"external_checks": [
            {"label": "slow", "command": ["tools/py", "checks/slow.py"]},
            {"label": "fast", "command": ["tools/py", "checks/fast.py"]},
            {"label": "empty"},
            {"label": "last", "command": ["tools/py", "checks/fast.py"]},
        ]}
        findings: list[lint.Finding] = []
        ran = lint.run_external_checks(config, os.path.join(self.root, "config.yaml"), None,
                                       findings)
        self.assertEqual(ran, 3)
        self.assertEqual([(f.check, f.path) for f in findings],
                         [("slow:probe", "slow.md"), ("fast:probe", "fast.md"),
                          ("empty:config", "config.yaml"), ("last:probe", "fast.md")])


# --- #26 rules files within what each tool takes in -----------------------------

class RulesSizeTest(RepoFixture):
    """What a tool would cut, measured the way that tool reads."""

    def setUp(self):
        super().setUp()
        self.config_path = os.path.join(self.root, "lint-config.yaml")
        self.config = {"rules_size": {
            "files": ["AGENTS.md", "AGENTS.override.md", "CLAUDE.md", "company/RULES.md",
                      ".agents/rules/*.md"],
            "limits": {
                "tool_file": {"measure": "bytes", "max": 100, "level": "ERROR",
                              "expand": "antigravity",
                              "files": ["AGENTS.md", ".agents/rules/*.md"],
                              "reason": "the tool cuts past this"},
                "tool_chain": {"measure": "chain_bytes", "max": 150, "level": "ERROR",
                               "reason": "the tool stops adding text"},
                "loader_lines": {"measure": "lines", "max": 5, "level": "WARN",
                                 "expand": "claude-code", "files": ["CLAUDE.md"],
                                 "reason": "a recommendation, nothing is cut"},
            },
        }}

    def check(self, scope: str | None = None) -> list[lint.Finding]:
        findings: list[lint.Finding] = []
        scope_abs = os.path.abspath(os.path.join(self.root, scope)) if scope else None
        lint.check_rules_size(self.config, self.config_path, scope_abs, findings)
        for f in findings:
            self.assertEqual(f.check, "rules-size")
        return findings

    def summary(self, scope: str | None = None) -> list[tuple[str, str]]:
        return sorted((f.level, f.path) for f in self.check(scope))

    def test_unconfigured_check_is_silent(self):
        self.write("AGENTS.md", "x" * 500)
        del self.config["rules_size"]
        self.assertEqual(self.check(), [])

    def test_file_past_a_cutting_limit_is_an_error_with_its_numbers(self):
        self.write("dept/AGENTS.md", "x" * 120)
        findings = self.check()
        self.assertEqual([(f.level, f.path) for f in findings], [("ERROR", "dept/AGENTS.md")])
        self.assertIn("120 bytes > 100 (tool_file)", findings[0].message)
        self.assertIn("the tool cuts past this", findings[0].message)

    def test_size_does_not_depend_on_the_checkouts_line_endings(self):
        # Git for Windows checks files out with CRLF (core.autocrlf=true) while scripts
        # write LF, so one commit used to measure differently per checkout and per station.
        self.config["rules_size"]["limits"]["tool_chain"]["max"] = 115
        for folder, eol in (("lf", b"\n"), ("crlf", b"\r\n")):
            path = os.path.join(self.root, folder, "AGENTS.md")
            os.makedirs(os.path.dirname(path))
            with open(path, "wb") as fh:
                fh.write((b"x" * 9 + eol) * 11)
        findings = sorted(self.check(), key=lambda f: f.path)
        self.assertEqual([(f.level, f.path) for f in findings],
                         [("ERROR", "crlf/AGENTS.md"), ("ERROR", "lf/AGENTS.md")])
        for f in findings:
            self.assertIn("110 bytes > 100 (tool_file)", f.message)
            self.assertNotIn("tool_chain", f.message)

    def test_budget_in_characters_counts_the_text_a_session_reads(self):
        # A budget is counted in the characters the harness loads: no YAML header, a Polish
        # letter as one character (two bytes), a CRLF as one line break.
        self.config["rules_size"]["limits"]["budget"] = {
            "measure": "chars", "max": 30, "level": "WARN", "files": ["company/RULES.md"],
            "reason": "the budget of the rules every session starts with"}
        header = "---\ndescription: a header the harness cuts\n---\n"
        self.write("company/RULES.md", header + "żółw\r\n" * 6)
        self.assertEqual(self.check(), [])  # 30 characters: at the limit, not past it
        self.write("company/RULES.md", header + "żółw\r\n" * 7)
        findings = self.check()
        self.assertEqual([(f.level, f.path) for f in findings], [("WARN", "company/RULES.md")])
        self.assertIn("35 characters > 30 (budget)", findings[0].message)

    def test_file_within_every_limit_is_silent(self):
        self.write("AGENTS.md", "short\n")
        self.write("CLAUDE.md", "@AGENTS.md\n")
        self.assertEqual(self.check(), [])

    def test_pattern_without_a_slash_names_a_file_at_any_depth(self):
        self.assertTrue(lint.rules_file_matches("a/b/AGENTS.md", ["AGENTS.md"]))
        self.assertTrue(lint.rules_file_matches("AGENTS.md", ["AGENTS.md"]))
        self.assertFalse(lint.rules_file_matches("a/RULES.md", ["company/RULES.md"]))
        self.assertTrue(lint.rules_file_matches("company/RULES.md", ["company/RULES.md"]))
        # a leading slash anchors the pattern at the root: the root file only, not one per department
        self.assertTrue(lint.rules_file_matches("AGENTS.md", ["/AGENTS.md"]))
        self.assertFalse(lint.rules_file_matches("dept/AGENTS.md", ["/AGENTS.md"]))

    def test_recommendation_is_a_warning(self):
        self.write("CLAUDE.md", "line\n" * 7)
        findings = self.check()
        self.assertEqual([(f.level, f.path) for f in findings], [("WARN", "CLAUDE.md")])
        self.assertIn("7 lines > 5 (loader_lines)", findings[0].message)

    def test_one_finding_per_level_lists_every_limit_crossed(self):
        self.config["rules_size"]["limits"]["loader_lines"]["files"] = ["AGENTS.md"]
        self.config["rules_size"]["limits"]["other_lines"] = {
            "measure": "lines", "max": 6, "level": "WARN", "reason": "another tool"}
        self.write("AGENTS.md", "x" * 80 + "\n" + "line\n" * 9)
        findings = self.check()
        self.assertEqual([(f.level, f.path) for f in findings],
                         [("ERROR", "AGENTS.md"), ("WARN", "AGENTS.md")])
        self.assertIn("(loader_lines)", findings[1].message)
        self.assertIn("(other_lines)", findings[1].message)

    def test_claude_code_imports_are_measured_with_their_importer(self):
        self.write("CLAUDE.md", "@AGENTS.md\n")
        self.write("AGENTS.md", "Rules.\n@docs/rules.md\n")
        self.write("docs/rules.md", "line\n" * 8)
        self.assertEqual(self.summary(), [("WARN", "docs/rules.md")])

    def test_import_in_code_or_an_email_address_is_not_followed(self):
        self.write("CLAUDE.md", "Write to hello@docs.md or use `@docs/a.md`.\n"
                                "```\n@docs/b.md\n```\n")
        for name in ("docs.md", "docs/a.md", "docs/b.md"):
            self.write(name, "line\n" * 8)
        self.assertEqual(self.check(), [])

    def test_imports_stop_after_four_hops(self):
        self.write("CLAUDE.md", "@h1.md\n")
        for i in range(1, 6):
            self.write(f"h{i}.md", f"@h{i + 1}.md\n")
        self.write("h6.md", "line\n" * 8)
        self.assertEqual(lint.with_claude_imports(["CLAUDE.md"]),
                         ["CLAUDE.md", "h1.md", "h2.md", "h3.md", "h4.md"])

    def test_antigravity_reference_is_measured_pasted(self):
        self.write("core.md", "x" * 90)
        self.write(".agents/rules/core-rule.md", "---\ntrigger: always_on\n---\n"
                                                 "@[Core](../../core.md)\n")
        findings = self.check()
        self.assertEqual([(f.level, f.path) for f in findings],
                         [("ERROR", ".agents/rules/core-rule.md")])
        self.assertIn("with core.md pasted in", findings[0].message)

    def test_reference_in_code_is_not_pasted(self):
        self.write("core.md", "x" * 90)
        self.write(".agents/rules/example.md", "Written like `@[Core](../../core.md)`.\n")
        self.assertEqual(self.check(), [])

    def test_unresolved_reference_is_reported(self):
        self.write(".agents/rules/broken.md", "@[Gone](../../gone.md)\n")
        findings = self.check()
        self.assertEqual([(f.level, f.path) for f in findings],
                         [("WARN", ".agents/rules/broken.md")])
        self.assertIn("resolves to no file", findings[0].message)

    def test_chain_prefers_the_override_in_each_directory(self):
        self.write("AGENTS.md", "x" * 10)
        self.write("AGENTS.override.md", "x" * 160)
        findings = self.check()
        self.assertEqual([(f.level, f.path) for f in findings], [("ERROR", "AGENTS.override.md")])
        self.assertIn("AGENTS.override.md 160 = 160 bytes > 150 (tool_chain)", findings[0].message)

    def test_chain_sums_the_files_down_to_the_start_directory(self):
        self.config["rules_size"]["limits"]["tool_chain"]["start_dirs"] = ["dept/team"]
        self.write("AGENTS.md", "x" * 80)
        self.write("dept/AGENTS.md", "x" * 50)
        self.write("dept/team/AGENTS.md", "x" * 40)
        findings = self.check()
        self.assertEqual([(f.level, f.path) for f in findings], [("ERROR", "dept/team/AGENTS.md")])
        self.assertIn("= 170 bytes > 150", findings[0].message)

    def test_known_exceedance_is_a_warning_with_its_reason(self):
        self.config["rules_size"]["known_exceedances"] = {"AGENTS.md": "trimmed in its own task"}
        self.write("AGENTS.md", "x" * 200)
        findings = self.check()
        self.assertEqual([(f.level, f.path) for f in findings], [("WARN", "AGENTS.md")])
        self.assertIn("known exceedance", findings[0].message)
        self.assertIn("200 bytes > 100 (tool_file)", findings[0].message)
        self.assertIn("= 200 bytes > 150 (tool_chain)", findings[0].message)
        self.assertIn("trimmed in its own task", findings[0].message)

    def test_known_exceedance_without_a_reason_is_reported_and_ignored(self):
        self.config["rules_size"]["known_exceedances"] = {"dept/AGENTS.md": " "}
        self.write("dept/AGENTS.md", "x" * 120)
        self.assertEqual(self.summary(), [("ERROR", "dept/AGENTS.md"), ("WARN", "lint-config.yaml")])

    def test_paid_debt_asks_for_the_entry_to_go(self):
        self.config["rules_size"]["known_exceedances"] = {"AGENTS.md": "trimmed in its own task",
                                                          "gone/AGENTS.md": "moved away"}
        self.write("AGENTS.md", "short\n")
        findings = self.check()
        self.assertEqual([(f.level, f.path) for f in findings],
                         [("WARN", "lint-config.yaml"), ("WARN", "lint-config.yaml")])
        self.assertIn("fits every threshold now", findings[0].message)
        self.assertIn("names no file", findings[1].message)

    def test_threshold_without_a_reason_is_an_error_and_still_applied(self):
        del self.config["rules_size"]["limits"]["tool_file"]["reason"]
        self.write("dept/AGENTS.md", "x" * 120)
        self.assertEqual(self.summary(), [("ERROR", "dept/AGENTS.md"), ("ERROR", "lint-config.yaml")])

    def test_malformed_threshold_is_reported_and_skipped(self):
        self.config["rules_size"]["limits"] = {
            "a": {"measure": "tokens", "max": 1, "reason": "r"},
            "b": {"measure": "bytes", "max": "lots", "reason": "r"},
        }
        self.write("AGENTS.md", "x" * 500)
        self.assertEqual(self.summary(), [("ERROR", "lint-config.yaml"), ("ERROR", "lint-config.yaml")])

    def test_scoped_run_reports_only_under_its_path(self):
        self.write("one/AGENTS.md", "x" * 120)
        self.write("two/AGENTS.md", "x" * 120)
        self.assertEqual(self.summary(scope="two"), [("ERROR", "two/AGENTS.md")])


# --- #27 dead paths in code -----------------------------------------------------

class DeadCodePathTest(unittest.TestCase):
    """What #27 reports out of the graph's list. The list itself is the graph's own test."""

    STATE = {"dead_code": [
        {"path": "tools/gen.py", "line": 3, "target": "context/projects/A/data/moved.md"},
        {"path": "context/projects/B/run.sh", "line": 7, "target": "context/projects/B/x"},
    ]}

    def run_check(self, state, scope=None):
        findings: list = []
        scope_abs = os.path.join(lint.REPO_ROOT, scope) if scope else None
        lint.check_dead_code_paths(state, scope_abs, findings)
        return findings

    def test_every_dead_path_is_an_error(self):
        found = self.run_check(self.STATE)
        self.assertEqual([(f.level, f.check, f.path) for f in found],
                         [("ERROR", "dead-code-path", "tools/gen.py"),
                          ("ERROR", "dead-code-path", "context/projects/B/run.sh")])
        self.assertIn("context-graph: ignore", found[0].message)

    def test_a_scope_catches_the_script_outside_it(self):
        """The file moved out of entity A; the script that breaks is in tools/."""
        found = self.run_check(self.STATE, scope="context/projects/A")
        self.assertEqual([f.path for f in found], ["tools/gen.py"])

    def test_a_scope_catches_the_script_inside_it(self):
        found = self.run_check(self.STATE, scope="context/projects/B")
        self.assertEqual([f.path for f in found], ["context/projects/B/run.sh"])

    def test_no_graph_is_silence_here(self):
        """Not configured, or #20 already said as an ERROR that neither check ran."""
        self.assertEqual(self.run_check(None), [])

    def test_capped_per_file(self):
        state = {"dead_code": [{"path": "tools/gen.py", "line": n, "target": f"context/x{n}"}
                               for n in range(8)]}
        found = self.run_check(state)
        self.assertEqual(len(found), lint.DEAD_CODE_FINDINGS_PER_FILE + 1)
        self.assertIn("3 more dead path(s)", found[-1].message)
        # The paths past the cap are named, so a reader filtering by a path it changed still finds its own — the
        # check of a settled synchronisation runs this part over the whole repository (third review of 6.12.2026).
        for n in range(5, 8):
            self.assertIn(f"`context/x{n}`", found[-1].message)
        self.assertNotIn("`context/x0`", found[-1].message)


# --- #28 a station example file carries names, not values -------------------------

# The placeholders the template's config ships, kept here as the fixture so these tests
# say what the check does with a given list, whatever a repository later puts in its own.
PLACEHOLDERS = [r"x{3,}", r"\.\.\.", r"^<.*>$", r"replace[_-]?me", r"changeme", r"^your[_-]"]
# A value that is no placeholder. Made up, and asserted absent from every finding.
REAL_VALUE = "s3cr3t-of-one-station-7Qd"


class DeadLinkTest(RepoFixture):
    """What #19 reports out of relink.py's scan: every kind it classifies needs a reason
    here, and a link a repair turned into a bare folder is a dead link, not a live one."""

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                       cwd=self.root, check=True, capture_output=True)

    def test_a_staged_move_and_a_bare_folder_are_reported(self):
        self.git("init", "-q")
        self.write("dept/data/positioning.md", "positioning\n")
        self.write("dept/data/contacts.md", "See [`positioning.md`](positioning.md).\n")
        self.write("dept/data/old.md", "Was a file: [`positioning.md`](../).\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "init")
        os.makedirs(os.path.join(self.root, "dept/data/talks"))
        self.git("mv", "dept/data/contacts.md", "dept/data/talks/contacts.md")
        findings: list = []
        lint.check_dead_links(None, findings)
        found = {f.path: f for f in findings}
        self.assertIn("a move staged in the index", found["dept/data/talks/contacts.md"].message)
        self.assertIn("`../positioning.md`", found["dept/data/talks/contacts.md"].message)
        self.assertEqual(found["dept/data/old.md"].level, "ERROR")
        self.assertIn("names no file", found["dept/data/old.md"].message)


class StationValueTest(unittest.TestCase):
    """How the right-hand side of one assignment is read before it is judged."""

    def test_quotes_come_off(self):
        self.assertEqual(lint.station_value(' "abc def" '), "abc def")
        self.assertEqual(lint.station_value("'abc'"), "abc")
        self.assertEqual(lint.station_value('""'), "")

    def test_a_comment_after_an_unquoted_value_is_not_the_value(self):
        self.assertEqual(lint.station_value("abc   # the workspace"), "abc")
        self.assertEqual(lint.station_value("   # fill this in"), "")
        self.assertEqual(lint.station_value("#fill this in"), "")

    def test_a_hash_inside_a_value_stays(self):
        self.assertEqual(lint.station_value("https://host.example/#part"), "https://host.example/#part")
        self.assertEqual(lint.station_value('"a # b"'), "a # b")


class StationExampleTest(RepoFixture):
    """What check #28 reports — and that it never repeats the value it found."""

    def setUp(self):
        super().setUp()
        self.config_path = os.path.join(self.root, "lint-config.yaml")
        self.config = {"station_example": {"files": [".env.example"],
                                           "placeholders": list(PLACEHOLDERS)}}

    def check(self, scope: str | None = None) -> list[lint.Finding]:
        findings: list[lint.Finding] = []
        scope_abs = os.path.abspath(os.path.join(self.root, scope)) if scope else None
        lint.check_station_example(self.config, self.config_path, scope_abs, findings)
        for f in findings:
            self.assertEqual(f.check, "station-example-value")
        return findings

    def test_real_value_is_an_error_naming_line_and_variable(self):
        self.write("tools/alpha/.env.example", f"""
            # The workspace this tool writes to.
            ALPHA_WORKSPACE_ID={REAL_VALUE}
            """)
        [finding] = self.check()
        self.assertEqual((finding.level, finding.path),
                         ("ERROR", "tools/alpha/.env.example"))
        self.assertTrue(finding.message.startswith("line 2: `ALPHA_WORKSPACE_ID`"),
                        finding.message)
        self.assertIn("deployment.yaml", finding.message)
        self.assertIn(".env", finding.message)

    def test_the_value_appears_in_no_field_of_the_finding(self):
        self.write("tools/alpha/.env.example", f"""
            ALPHA_API_KEY={REAL_VALUE}
            export ALPHA_TOKEN="{REAL_VALUE}"
            ALPHA_URL='{REAL_VALUE}'   # a comment
            """)
        findings = self.check()
        self.assertEqual(len(findings), 3)
        for f in findings:
            for field in (f.level, f.check, f.path, f.message, f.as_line()):
                self.assertNotIn(REAL_VALUE, field)
                self.assertNotIn(REAL_VALUE[:8], field)

    def test_placeholders_are_silent(self):
        self.write(".env.example", """
            ALPHA_API_KEY=key_xxxxxxxxxxxxxxxxx
            BETA_API_KEY=sk-...
            GAMMA_API_KEY=<paste the key here>
            DELTA_TOKEN=tok_live_xxx_replace_me
            EPSILON_PASSWORD=changeme
            ZETA_API_KEY=your_api_key
            ETA_API_KEY=REPLACE-ME
            """)
        self.assertEqual(self.check(), [])

    def test_empty_value_is_silent(self):
        self.write(".env.example", """
            ALPHA_API_KEY=
            BETA_API_KEY=""
            GAMMA_API_KEY=   # set on each station
            export DELTA_API_KEY=
            """)
        self.assertEqual(self.check(), [])

    def test_commented_line_is_silent(self):
        self.write(".env.example", f"""
            # ALPHA_ENV={REAL_VALUE}
              # export BETA_ENV={REAL_VALUE}
            not an assignment at all
            """)
        self.assertEqual(self.check(), [])

    def test_export_prefix_is_an_assignment_like_any_other(self):
        self.write(".env.example", 'export ALPHA_ENV="production"\n')
        [finding] = self.check()
        self.assertTrue(finding.message.startswith("line 1: `ALPHA_ENV`"), finding.message)
        self.assertNotIn("production", finding.message)

    def test_one_finding_per_line_and_no_cap(self):
        self.write(".env.example",
                   "".join(f"ALPHA_{i}=value-{i}-of-a-station\n" for i in range(8)))
        findings = self.check()
        self.assertEqual(len(findings), 8)
        self.assertTrue(all(f.level == "ERROR" for f in findings))

    def test_only_files_the_config_names_are_read(self):
        self.write("tools/alpha/.env.sample", f"ALPHA_API_KEY={REAL_VALUE}\n")
        self.write("tools/alpha/settings.env", f"ALPHA_API_KEY={REAL_VALUE}\n")
        self.assertEqual(self.check(), [])

    def test_pattern_with_a_slash_names_one_path(self):
        self.write("tools/alpha/.env.example", f"ALPHA_API_KEY={REAL_VALUE}\n")
        self.write("tools/beta/.env.example", f"BETA_API_KEY={REAL_VALUE}\n")
        self.config["station_example"]["files"] = ["tools/beta/.env.example"]
        self.assertEqual([f.path for f in self.check()], ["tools/beta/.env.example"])

    def test_placeholder_match_ignores_case_and_is_a_search(self):
        self.write(".env.example", "ALPHA_API_KEY=prefix_XXXX_suffix\n")
        self.assertEqual(self.check(), [])

    def test_without_placeholders_every_value_is_a_value(self):
        self.write(".env.example", "ALPHA_API_KEY=key_xxxxxxxx\n")
        self.config["station_example"]["placeholders"] = []
        self.assertEqual(len(self.check()), 1)

    def test_unreadable_placeholder_is_an_error_against_the_config(self):
        self.write(".env.example", "ALPHA_API_KEY=key_xxxxxxxx\n")
        self.config["station_example"]["placeholders"] = ["x{3,}", "([unclosed"]
        [finding] = self.check()
        self.assertEqual((finding.level, finding.path), ("ERROR", "lint-config.yaml"))
        self.assertIn("not a regular expression", finding.message)

    def test_unconfigured_check_is_silent(self):
        self.write(".env.example", f"ALPHA_API_KEY={REAL_VALUE}\n")
        del self.config["station_example"]
        self.assertEqual(self.check(), [])
        self.config["station_example"] = {"files": [], "placeholders": list(PLACEHOLDERS)}
        self.assertEqual(self.check(), [])

    def test_scoped_run_reports_only_inside_its_scope(self):
        self.write("tools/alpha/.env.example", f"ALPHA_API_KEY={REAL_VALUE}\n")
        self.write("tools/beta/.env.example", f"BETA_API_KEY={REAL_VALUE}\n")
        self.assertEqual([f.path for f in self.check(scope="tools/beta")],
                         ["tools/beta/.env.example"])

    def test_the_station_file_itself_is_never_opened(self):
        """`.env` is ignored by git, so it is outside the set the check reads — even
        under a pattern wide enough to match it."""
        if shutil.which("git") is None:
            self.skipTest("git is not available")
        subprocess.run(["git", "init", "-q", self.root], check=True, capture_output=True)
        self.write(".gitignore", ".env\n")
        self.write("tools/alpha/.env", f"ALPHA_API_KEY={REAL_VALUE}\n")
        self.write("tools/alpha/.env.example", "ALPHA_API_KEY=\n")
        self.config["station_example"]["files"] = [".env*"]
        self.assertEqual(self.check(), [])


# --- #29 a deployment identifier in the code of a tool ----------------------------

# Made-up identifiers in the shape of the fixture pattern below: three letters, 14 more.
BASE_ID = "bseAAAAAAAAAAAAAA"
TABLE_ID = "tabBBBBBBBBBBBBBB"


def make_directory_link(case: unittest.TestCase, target: str, link: str) -> None:
    """The link the skill-linking script makes on this system: a junction on Windows,
    which needs no privilege, a symlink elsewhere."""
    if os.name == "nt":
        import _winapi  # noqa: PLC0415 — Windows only
        _winapi.CreateJunction(target, link)
        return
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError as exc:
        case.skipTest(f"cannot create a directory link here: {exc}")


class IdentifierInCodeTest(RepoFixture):
    """What check #29 reports, where it looks, and what an exemption has to carry."""

    def setUp(self):
        super().setUp()
        self.config_path = os.path.join(self.root, "lint-config.yaml")
        self.config = {"deployment_identifiers": {
            "patterns": [{"name": "record-system id",
                          "regex": r"\b(?:bse|tab)[A-Za-z0-9]{14}\b"}],
            "include": ["tools/**", "skills/**"],
            "entity_include": ["tools/**"],
            "extensions": [".py", ".sh", ".mjs"],
            "exclude": ["**/test_*.py", "**/tests", "**/archive"],
            "exempt": {},
        }}

    def check(self, scope: str | None = None,
              entities: list[str] | None = None) -> list[lint.Finding]:
        findings: list[lint.Finding] = []
        scope_abs = os.path.abspath(os.path.join(self.root, scope)) if scope else None
        ents = [os.path.join(self.root, *e.split("/")) for e in entities or []]
        lint.check_identifier_in_code(self.config, self.config_path, scope_abs, ents, findings)
        for f in findings:
            self.assertEqual(f.check, "identifier-in-code")
        return findings

    def summary(self, **kwargs) -> list[tuple[str, str]]:
        return sorted((f.level, f.path) for f in self.check(**kwargs))

    def test_identifier_in_code_is_an_error_naming_line_identifier_and_pattern(self):
        self.write("tools/alpha/sync.py", f"""
            import os

            BASE = "{BASE_ID}"
            """)
        [finding] = self.check()
        self.assertEqual((finding.level, finding.path), ("ERROR", "tools/alpha/sync.py"))
        self.assertTrue(finding.message.startswith(f"line 3: `{BASE_ID}` (record-system id)"),
                        finding.message)
        self.assertIn("deployment.yaml", finding.message)
        self.assertIn("tools/deployment/deployment.py", finding.message)

    def test_identifier_in_a_comment_and_in_a_docstring_counts(self):
        self.write("tools/alpha/sync.py", f'''
            """Reads the base {BASE_ID}."""
            # the table is {TABLE_ID}
            ''')
        findings = self.check()
        self.assertEqual([f.message.split(":")[0] for f in findings], ["line 1", "line 2"])

    def test_shell_and_module_scripts_are_code(self):
        self.write("tools/alpha/run.sh", f"curl https://api.example/v0/{BASE_ID}\n")
        self.write("skills/alpha/scripts/push.mjs", f"const table = '{TABLE_ID}';\n")
        self.assertEqual(self.summary(), [("ERROR", "skills/alpha/scripts/push.mjs"),
                                          ("ERROR", "tools/alpha/run.sh")])

    def test_two_identifiers_on_one_line_make_one_finding(self):
        self.write("tools/alpha/sync.py", f'URL = "/{BASE_ID}/{TABLE_ID}/{BASE_ID}"\n')
        [finding] = self.check()
        self.assertEqual(finding.message.count(BASE_ID), 1)
        self.assertIn(TABLE_ID, finding.message)

    def test_file_with_an_extension_off_the_list_is_not_read(self):
        self.write("tools/alpha/deployment.yaml", f"crm_base: {BASE_ID}\n")
        self.write("tools/alpha/README.md", f"The base is `{BASE_ID}`.\n")
        self.write("tools/alpha/schema.json", f'{{"base": "{BASE_ID}"}}\n')
        self.write("tools/alpha/run", f"echo {BASE_ID}\n")
        self.assertEqual(self.check(), [])

    def test_extension_match_ignores_case(self):
        self.write("tools/alpha/Sync.PY", f'BASE = "{BASE_ID}"\n')
        self.assertEqual(len(self.check()), 1)

    def test_test_files_are_excluded(self):
        self.write("tools/alpha/test_sync.py", f'BASE = "{BASE_ID}"\n')
        self.write("tools/alpha/tests/fixture.py", f'BASE = "{BASE_ID}"\n')
        self.write("tools/alpha/archive/old.py", f'BASE = "{BASE_ID}"\n')
        self.assertEqual(self.check(), [])

    def test_file_outside_the_included_paths_is_not_read(self):
        self.write("scripts/sync.py", f'BASE = "{BASE_ID}"\n')
        self.write("departments/SALES/data/sync.py", f'BASE = "{BASE_ID}"\n')
        self.assertEqual(self.check(entities=["departments/SALES"]), [])

    def test_a_directory_reached_only_through_a_link_is_not_read(self):
        # The skill-linking script exposes a department's tool as `tools/<tool>`: a symlink
        # on macOS, a junction on Windows. `os.walk` skips the first and enters the second,
        # so without the rule the same file was reported twice on Windows only, under a
        # path no exemption names (2026-10-01: 10 of 11 linter errors on one station).
        self.write("departments/SALES/tools/crm/push.py", f'BASE = "{BASE_ID}"\n')
        target = os.path.join(self.root, "departments", "SALES", "tools", "crm")
        link = os.path.join(self.root, "tools", "crm")
        os.makedirs(os.path.dirname(link))
        make_directory_link(self, target, link)
        self.write("tools/alpha/sync.py", f'BASE = "{BASE_ID}"\n')
        self.assertEqual(self.summary(), [("ERROR", "tools/alpha/sync.py")])
        self.assertEqual(sorted(lint._configured_files({"include": ["tools/**"]}, [])),
                         ["tools/alpha/sync.py"])

    def test_a_link_is_not_read_on_a_python_without_isjunction(self):
        # `os.path.isjunction` arrived in Python 3.12 and `tools/py` accepts 3.10. Without it
        # a junction still has to count as a link, by its reparse tag — on 3.11 the junction
        # to a department's tool gave false errors on a Windows station (2026-11-19).
        self.write("departments/SALES/tools/crm/push.py", f'BASE = "{BASE_ID}"\n')
        target = os.path.join(self.root, "departments", "SALES", "tools", "crm")
        link = os.path.join(self.root, "tools", "crm")
        os.makedirs(os.path.dirname(link))
        make_directory_link(self, target, link)
        self.write("tools/alpha/sync.py", f'BASE = "{BASE_ID}"\n')
        with mock.patch.object(os.path, "isjunction", None, create=True):
            self.assertEqual(sorted(lint._configured_files({"include": ["tools/**"]}, [])),
                             ["tools/alpha/sync.py"])

    def test_entity_include_is_resolved_against_every_entity(self):
        self.write("departments/SALES/tools/crm/push.py", f'BASE = "{BASE_ID}"\n')
        self.write("departments/SALES/projects/EXPORT/tools/x.py", f'T = "{TABLE_ID}"\n')
        found = self.summary(entities=["departments/SALES", "departments/SALES/projects/EXPORT"])
        self.assertEqual(found, [("ERROR", "departments/SALES/projects/EXPORT/tools/x.py"),
                                 ("ERROR", "departments/SALES/tools/crm/push.py")])

    def test_a_word_that_is_not_an_identifier_is_silent(self):
        self.write("tools/alpha/sync.py", """
            table = "tab"           # too short
            tabulated_results = []  # an underscore breaks the run of 14
            """)
        self.assertEqual(self.check(), [])

    def test_exempt_directory_with_a_reason_is_silent(self):
        self.write("tools/alpha/one_base/tables.py", f'T = "{TABLE_ID}"\n')
        self.write("tools/alpha/one_base/deep/more.py", f'B = "{BASE_ID}"\n')
        self.config["deployment_identifiers"]["exempt"] = {
            "tools/alpha/one_base": "scripts of one named base, not a tool another deployment takes"}
        self.assertEqual(self.check(), [])

    def test_exempt_file_with_a_reason_is_silent_and_its_sibling_is_not(self):
        self.write("tools/alpha/legacy.py", f'T = "{TABLE_ID}"\n')
        self.write("tools/alpha/legacy_helper.py", f'T = "{TABLE_ID}"\n')
        self.config["deployment_identifiers"]["exempt"] = {
            "tools/alpha/legacy.py": "dead branch kept until its owner decides"}
        self.assertEqual(self.summary(), [("ERROR", "tools/alpha/legacy_helper.py")])

    def test_exempt_directory_does_not_cover_a_sibling_sharing_its_prefix(self):
        self.write("tools/alpha/one_base/tables.py", f'T = "{TABLE_ID}"\n')
        self.write("tools/alpha/one_base_v2/tables.py", f'T = "{TABLE_ID}"\n')
        self.config["deployment_identifiers"]["exempt"] = {"tools/alpha/one_base/": "one base"}
        self.assertEqual(self.summary(), [("ERROR", "tools/alpha/one_base_v2/tables.py")])

    def test_exemption_without_a_reason_is_an_error_and_the_path_is_checked(self):
        self.write("tools/alpha/one_base/tables.py", f'T = "{TABLE_ID}"\n')
        for blank in ("", "   ", None):
            self.config["deployment_identifiers"]["exempt"] = {"tools/alpha/one_base": blank}
            findings = self.check()
            self.assertEqual(sorted((f.level, f.path) for f in findings),
                             [("ERROR", "lint-config.yaml"),
                              ("ERROR", "tools/alpha/one_base/tables.py")], blank)
            [against_config] = [f for f in findings if f.path == "lint-config.yaml"]
            self.assertIn("has no reason", against_config.message)

    def test_exemption_that_exempts_nothing_is_a_warning(self):
        self.write("tools/alpha/clean/tables.py", "T = None\n")
        self.write("tools/alpha/notes/README.md", f"`{TABLE_ID}`\n")
        self.config["deployment_identifiers"]["exempt"] = {
            "tools/alpha/clean": "was one base once",
            "tools/alpha/notes": "identifier only in a file the check does not read",
            "tools/alpha/gone": "the directory was removed",
        }
        findings = self.check()
        self.assertEqual([(f.level, f.path) for f in findings],
                         [("WARN", "lint-config.yaml")] * 3)
        messages = " | ".join(f.message for f in findings)
        self.assertIn("`tools/alpha/clean` holds no deployment identifier", messages)
        self.assertIn("`tools/alpha/notes` holds no deployment identifier", messages)
        self.assertIn("`tools/alpha/gone` names no file or directory", messages)
        self.assertEqual(messages.count("drop the entry"), 3)

    def test_findings_are_capped_and_the_remaining_lines_named(self):
        cap = lint.IDENTIFIER_FINDINGS_PER_FILE
        self.assertEqual(cap, 5)
        self.write("tools/alpha/sync.py",
                   "".join(f'T{i} = "{TABLE_ID}"\n' for i in range(cap + 2)))
        findings = self.check()
        self.assertEqual(len(findings), cap + 1)
        tail = findings[-1].message
        self.assertTrue(tail.startswith("(+2 more lines"), tail)
        self.assertIn(f"{cap + 1}, {cap + 2}", tail)
        self.assertTrue(all(f.level == "ERROR" for f in findings))

    def test_unconfigured_check_is_silent(self):
        self.write("tools/alpha/sync.py", f'BASE = "{BASE_ID}"\n')
        self.config["deployment_identifiers"]["patterns"] = []
        self.assertEqual(self.check(), [])
        del self.config["deployment_identifiers"]
        self.assertEqual(self.check(), [])

    def test_patterns_without_extensions_are_an_error_against_the_config(self):
        self.write("tools/alpha/sync.py", f'BASE = "{BASE_ID}"\n')
        self.config["deployment_identifiers"]["extensions"] = []
        [finding] = self.check()
        self.assertEqual((finding.level, finding.path), ("ERROR", "lint-config.yaml"))
        self.assertIn("`extensions`", finding.message)

    def test_malformed_pattern_is_an_error_and_the_others_still_run(self):
        self.write("tools/alpha/sync.py", f'BASE = "{BASE_ID}"\n')
        self.config["deployment_identifiers"]["patterns"] += [
            {"name": "broken", "regex": "([unclosed"}, {"regex": "no-name"}, "not a mapping"]
        findings = self.check()
        self.assertEqual(sorted((f.level, f.path) for f in findings),
                         [("ERROR", "lint-config.yaml")] * 3 + [("ERROR", "tools/alpha/sync.py")])

    def test_scoped_run_reports_only_inside_its_scope(self):
        self.write("tools/alpha/sync.py", f'BASE = "{BASE_ID}"\n')
        self.write("tools/beta/sync.py", f'BASE = "{BASE_ID}"\n')
        self.config["deployment_identifiers"]["exempt"] = {"tools/alpha/gone": "removed"}
        self.assertEqual(self.summary(scope="tools/beta"), [("ERROR", "tools/beta/sync.py")])

    def test_interpreter_check_reads_the_same_files_as_before(self):
        """#25 and #29 expand `include` / `entity_include` / `exclude` with one function."""
        self.write("skills/a/SKILL.md", "x\n")
        self.write("skills/a/archive/old.md", "x\n")
        self.write("departments/SALES/skills/b/SKILL.md", "x\n")
        self.write("tools/py", "x\n")
        config = {"interpreter_by_name": {"include": ["skills/**", "tools/**"],
                                          "entity_include": ["skills/**"],
                                          "exclude": ["**/archive"]}}
        entity = os.path.join(self.root, "departments", "SALES")
        self.assertEqual(lint.interpreter_scan_files(config, [entity]),
                         ["departments/SALES/skills/b/SKILL.md", "skills/a/SKILL.md"])


# --- #30 references to a section by name ---------------------------------------

GUIDE = """
    # Guide

    ## Pricing

    text

    ## Billing

    ### Limits

    text

    ## Support plans

    ### Limits

    text

    ## 2. Źródła prawdy

    text
    """


class SectionRefTest(RepoFixture):
    """What check #30 reports — and the shapes of a reference it must not miss, since a
    shape it does not recognise passes unchecked and reads exactly like one that landed."""

    def setUp(self):
        super().setUp()
        self.config = {"section_refs": {"include": ["skills/**", "template/skills/**"],
                                        "entity_include": ["skills/**"],
                                        "exclude": ["**/archive"]}}
        self.write("docs/guide.md", GUIDE)

    def check(self, scope: str | None = None,
              entities: list[str] | None = None) -> list[lint.Finding]:
        findings: list[lint.Finding] = []
        scope_abs = os.path.abspath(os.path.join(self.root, scope)) if scope else None
        ents = [os.path.join(self.root, *e.split("/")) for e in entities or []]
        lint.check_section_refs(self.config, scope_abs, ents, findings)
        for f in findings:
            self.assertEqual(f.check, "section-ref")
        return findings

    def skill(self, body: str, path: str = "skills/alpha/SKILL.md") -> None:
        self.write(path, "# Alpha\n\n" + textwrap.dedent(body).lstrip("\n"))

    def test_a_name_landing_on_one_heading_is_silent(self):
        self.skill("Read `docs/guide.md` → „Pricing” first.\n")
        self.assertEqual(self.check(), [])

    def test_a_renamed_heading_is_an_error_naming_line_file_name_and_the_tree_command(self):
        self.skill("""
            Intro.

            Read `docs/guide.md` → „Prices” first.
            """)
        [finding] = self.check()
        self.assertEqual((finding.level, finding.path), ("ERROR", "skills/alpha/SKILL.md"))
        self.assertTrue(finding.message.startswith("line 5: `docs/guide.md` → „Prices”"),
                        finding.message)
        self.assertIn("no heading in `docs/guide.md`", finding.message)
        self.assertIn("sections.py tree docs/guide.md", finding.message)

    def test_a_name_landing_on_two_headings_lists_both(self):
        self.skill("See `docs/guide.md` → *Limits*.\n")
        [finding] = self.check()
        self.assertEqual(finding.level, "ERROR")
        self.assertIn("matches 2 headings", finding.message)
        self.assertIn("line 9 „Limits”", finding.message)
        self.assertIn("line 15 „Limits”", finding.message)

    def test_the_name_is_matched_by_the_sections_module(self):
        # No diacritics and no numbering — the `section` command's steps, not an equality.
        self.skill('See `docs/guide.md` → „Zrodla prawdy". Also *Support*.\n'
                   'And `docs/guide.md` → *Support*.\n')
        self.assertEqual(self.check(), [])

    def test_a_chain_looks_inside_the_section_named_before(self):
        self.skill("See `docs/guide.md` → „Billing” → „Limits”.\n")
        self.assertEqual(self.check(), [])

    def test_a_chain_reports_a_name_missing_inside_its_parent(self):
        self.skill("See `docs/guide.md` → „Pricing” → „Limits” → „Anything”.\n")
        [finding] = self.check()
        self.assertIn("„Limits” matches no heading in „Pricing” of `docs/guide.md`",
                      finding.message)

    def test_names_beside_each_other_are_each_checked(self):
        self.skill("""
            See `docs/guide.md` → *Pricing*, *Contact* and *Billing*.
            Then `docs/guide.md` → „Pricing” i „Nowhere”.
            """)
        findings = self.check()
        self.assertEqual([f.message.split(" — ")[0] for f in findings],
                         ["line 3: `docs/guide.md` → „Contact” matches no heading in "
                          "`docs/guide.md`",
                          "line 4: `docs/guide.md` → „Nowhere” matches no heading in "
                          "`docs/guide.md`"])

    def test_a_sibling_after_a_chain_looks_in_the_same_parent(self):
        self.skill("See `docs/guide.md` → „Billing” → „Limits”, „Pricing”.\n")
        [finding] = self.check()
        self.assertIn("„Pricing” matches no heading in „Billing”", finding.message)

    def test_every_shape_of_a_reference_is_read(self):
        self.write("skills/alpha/near.md", "# Near\n\n## Here\n")
        self.skill("""
            1. `docs/guide.md` → „Missing one" with a straight closing quote.
            2. [the guide](../../docs/guide.md#pricing) → „Missing two”.
            3. [`guide`](../../docs/guide.md) → *Missing three*.
            4. near.md → „Missing four”.
            5. `docs/guide.md`
               → „Missing five” on the next line.
            6. `docs/guide.md` → "Missing six".
            """)
        found = [f.message.split(" — ")[0].split(" → ")[1] for f in self.check()[:5]]
        self.assertEqual(found, ["„Missing one” matches no heading in `docs/guide.md`",
                                 "„Missing two” matches no heading in `docs/guide.md`",
                                 "„Missing three” matches no heading in `docs/guide.md`",
                                 "„Missing four” matches no heading in `skills/alpha/near.md`",
                                 "„Missing five” matches no heading in `docs/guide.md`"])
        self.assertEqual(len(self.check()), 5 + 1, "the sixth is summed up in one finding")

    def test_bold_and_code_after_the_arrow_are_not_names(self):
        self.skill("`docs/guide.md` → **Missing**, `docs/guide.md` → `Missing`.\n")
        self.assertEqual(self.check(), [])

    def test_a_reference_inside_a_code_block_is_an_example(self):
        self.skill("""
            ```
            `docs/guide.md` → „Missing”
            ```
            """)
        self.assertEqual(self.check(), [])

    def test_the_file_is_found_in_the_nearest_directory_above(self):
        self.write("AGENTS.md", "# Pointer\n\n## Three parts\n")
        self.write("template/AGENTS.md", "# Rules\n\n## Trust\n")
        self.skill("See `AGENTS.md` → *Trust*.\n", path="template/skills/alpha/SKILL.md")
        self.assertEqual(self.check(), [])
        self.skill("See `AGENTS.md` → *Trust*.\n")
        [finding] = self.check()
        self.assertEqual(finding.path, "skills/alpha/SKILL.md")
        self.assertIn("no heading in `AGENTS.md`", finding.message)

    def test_the_file_is_found_by_the_end_of_its_path(self):
        self.write("departments/SALES/data/copy/cold.md", "# Cold\n\n## Skeleton\n")
        self.skill("Use `copy/cold.md` → „Skeleton”, then `copy/cold.md` → „Missing”.\n",
                   path="departments/SALES/skills/beta/SKILL.md")
        [finding] = self.check(entities=["departments/SALES"])
        self.assertIn("no heading in `departments/SALES/data/copy/cold.md`", finding.message)

    def test_a_file_not_found_or_found_twice_is_a_warning(self):
        self.write("one/copy/cold.md", "# Cold\n")
        self.write("two/copy/cold.md", "# Cold\n")
        self.skill("Use `copy/cold.md` → „Skeleton” and `missing.md` → „Anything”.\n")
        findings = self.check()
        self.assertEqual([f.level for f in findings], ["WARN", "WARN"])
        self.assertIn("2 files end with that path", findings[0].message)
        self.assertIn("not checked", findings[0].message)
        self.assertIn("no file found", findings[1].message)

    def test_a_link_is_resolved_from_its_own_directory_only(self):
        self.skill("[guide](docs/guide.md) → „Pricing”.\n")
        [finding] = self.check()
        self.assertEqual(finding.level, "WARN")
        self.assertIn("no file at that link's target", finding.message)

    def test_files_outside_the_configured_reach_are_not_read(self):
        self.write("notes/a.md", "`docs/guide.md` → „Missing”\n")
        self.write("skills/alpha/archive/old.md", "`docs/guide.md` → „Missing”\n")
        self.write("departments/SALES/data/x.md", "`docs/guide.md` → „Missing”\n")
        self.write("skills/alpha/scripts/run.py", "# `docs/guide.md` → „Missing”\n")
        self.assertEqual(self.check(entities=["departments/SALES"]), [])
        self.write("departments/SALES/skills/b/SKILL.md", "`docs/guide.md` → „Missing”\n")
        self.assertEqual([f.path for f in self.check(entities=["departments/SALES"])],
                         ["departments/SALES/skills/b/SKILL.md"])

    def test_scoped_run_reports_only_inside_its_scope(self):
        self.skill("`docs/guide.md` → „Missing”\n")
        self.skill("`docs/guide.md` → „Missing”\n", path="skills/beta/SKILL.md")
        self.assertEqual([f.path for f in self.check(scope="skills/beta")],
                         ["skills/beta/SKILL.md"])

    def test_a_sections_module_that_will_not_load_is_an_exception_naming_its_path(self):
        # The run turns it into one ERROR (MarkdownParserTest); the check alone never
        # passes the references unread.
        self.skill("`docs/guide.md` → „Missing”\n")
        missing = os.path.join(self.root, "nowhere", "sections.py")
        saved = (lint.SECTIONS_PATH, lint._sections)
        lint.SECTIONS_PATH, lint._sections = missing, None
        try:
            with self.assertRaises(lint.ParserUnavailable) as caught:
                self.check()
        finally:
            lint.SECTIONS_PATH, lint._sections = saved
        self.assertIn(missing, str(caught.exception))

    def test_without_the_config_key_the_check_is_silent(self):
        self.skill("`docs/guide.md` → „Missing”\n")
        self.config = {}
        self.assertEqual(self.check(), [])


# --- the Markdown parser the checks borrow ----------------------------------------

class MarkdownParserTest(RepoFixture):
    """#22, #26 and #30 read Markdown through the heading-tree script's parser — the file
    a script outside the template loads to write a heading #22 guards — and through nothing
    else."""

    CONFIG = "scan_roots:\n  - path: context/projects\n    index: _index.md\n    anchor: project.md\n"

    def run_lint(self) -> list[lint.Finding]:
        self.write("context/projects/_index.md", "# Projects\n\n## Changelog\n- 2026-10-07 a\n")
        config_path = self.write("config.yaml", self.CONFIG)
        return lint.run(lint.load_config(config_path), None, datetime.date(2026, 10, 7), config_path)

    def test_the_linter_keeps_no_parser_of_its_own(self):
        for name in ("_fence_run", "_heading_text", "ATX_CLOSING_RE"):
            self.assertFalse(hasattr(lint, name), f"lint.py defines {name} again")

    def test_it_loads_the_heading_tree_script_beside_it(self):
        here = os.path.dirname(os.path.abspath(lint.__file__))
        expected = os.path.realpath(os.path.join(here, os.pardir, "sections", "sections.py"))
        self.assertEqual(os.path.realpath(lint.sections_module().__file__), expected)
        self.assertEqual(lint.sections_module().atx_heading("## Changelog ##"), (2, "Changelog"))

    def test_a_parser_that_will_not_load_is_one_error_and_the_markdown_checks_do_not_run(self):
        missing = os.path.join(self.root, "nowhere", "sections.py")
        saved = (lint.SECTIONS_PATH, lint._sections)
        lint.SECTIONS_PATH, lint._sections = missing, None
        try:
            findings = self.run_lint()
        finally:
            lint.SECTIONS_PATH, lint._sections = saved
        errors = [f for f in findings if f.level == "ERROR"]
        self.assertEqual([f.check for f in errors], ["markdown-parser"], "and no index-log: #22 did not run")
        self.assertIn(missing, errors[0].message)
        self.assertIn("#22, #26 and #30", errors[0].message)

    def test_a_file_at_the_path_that_is_no_parser_is_the_same_error(self):
        impostor = self.write("elsewhere/sections.py", "TARGET = 'a forwarder, not the parser'\n")
        saved = (lint.SECTIONS_PATH, lint._sections)
        lint.SECTIONS_PATH, lint._sections = impostor, None
        try:
            with self.assertRaises(lint.ParserUnavailable) as caught:
                lint.sections_module()
        finally:
            lint.SECTIONS_PATH, lint._sections = saved
        self.assertIn("it defines no fence_run", str(caught.exception))

    def test_with_the_parser_the_run_reads_the_index(self):
        self.assertIn(("ERROR", "index-log"), [(f.level, f.check) for f in self.run_lint()])


# --- #31 a declared scope that holds nothing -------------------------------------

class EmptyScopeTest(RepoFixture):
    """What check #31 calls empty, where a declaration comes from, and what an exemption
    has to carry. Containers from the task contract go through `apply_layout()`, the way the
    run and a heartbeat signal reach them."""

    def setUp(self):
        super().setUp()
        self.config_path = os.path.join(self.root, "lint-config.yaml")
        self.config = {
            "scan_roots": [{"name": "projects", "path": "context/projects",
                            "required_files": ["status.md"], "index": "_index.md"}],
            "file_scopes": [],
        }

    def tearDown(self):
        lint.NESTED_ENTITY_ROOTS.clear()
        super().tearDown()

    def check(self, scope: str | None = None, contract: dict | None = None) -> list[lint.Finding]:
        layout = None
        if contract is not None:
            self.config["task_registry"] = contract
            problems, layout = lint.apply_layout(self.config)
            self.assertEqual(problems, [])
            self.assertIsNotNone(layout)
        findings: list[lint.Finding] = []
        scope_abs = os.path.abspath(os.path.join(self.root, scope)) if scope else None
        lint.check_empty_scopes(self.config, self.config_path, scope_abs, layout, findings)
        for f in findings:
            self.assertEqual((f.level, f.check), ("WARN", "empty-scope"))
        return findings

    def paths(self, **kwargs) -> list[str]:
        return sorted(f.path for f in self.check(**kwargs))

    def test_empty_folder_scan_root_is_one_warning(self):
        self.write("context/projects/_index.md", "# Projects\n")
        self.write("context/projects/_archive/OLD/status.md", "x\n")
        self.write("context/projects/.hidden/status.md", "x\n")
        self.write("context/projects/notes.md", "a file is not a folder-shaped entity\n")
        [finding] = self.check()
        self.assertEqual(finding.path, "context/projects")
        self.assertIn("the linter config (`scan_roots`)", finding.message)
        self.assertIn("holds no entity", finding.message)
        self.assertIn("empty_scope_exempt", finding.message)

    def test_scan_root_with_one_entity_is_silent(self):
        self.write("context/projects/_index.md", "# Projects\n")
        self.write("context/projects/ALPHA/status.md", "x\n")
        self.assertEqual(self.check(), [])

    def test_declared_scan_root_without_a_directory_is_a_warning(self):
        [finding] = self.check()
        self.assertEqual(finding.path, "context/projects")
        self.assertIn("has no directory", finding.message)

    def test_file_scope_holding_only_underscore_files_is_a_warning(self):
        self.write("context/projects/ALPHA/status.md", "x\n")
        self.config["file_scopes"] = [{"name": "prospects", "path": "context/prospects",
                                       "index": "_index.md"}]
        self.write("context/prospects/_index.md", "# Prospects\n")
        self.write("context/prospects/_template.md", "# Template\n")
        self.write("context/prospects/acme/notes.md", "a folder is not a file-shaped entity\n")
        self.write("context/prospects/acme.txt", "not Markdown\n")
        [finding] = self.check()
        self.assertEqual(finding.path, "context/prospects")
        self.assertIn("the linter config (`file_scopes`)", finding.message)
        self.assertIn("entity file", finding.message)

    def test_file_scope_with_one_entity_file_is_silent(self):
        self.write("context/projects/ALPHA/status.md", "x\n")
        self.config["file_scopes"] = [{"name": "prospects", "path": "context/prospects",
                                       "index": "_index.md"}]
        self.write("context/prospects/_index.md", "# Prospects\n")
        self.write("context/prospects/acme.md", "# Acme\n")
        self.assertEqual(self.check(), [])

    def test_flat_root_of_the_contract_is_declared_too(self):
        self.write("context/projects/ALPHA/status.md", "x\n")
        self.write("context/clients/_index.md", "# Clients\n")
        [finding] = self.check(contract={"entity_roots": ["context/projects", "context/clients"]})
        self.assertEqual(finding.path, "context/clients")
        self.assertIn("the task contract (`entity_roots`)", finding.message)

    def test_path_declared_in_the_config_and_the_contract_is_one_finding(self):
        self.write("context/projects/_index.md", "# Projects\n")
        [finding] = self.check(contract={"entity_roots": ["context/projects/"]})
        self.assertEqual(finding.path, "context/projects")
        self.assertIn("the linter config (`scan_roots`) and the task contract (`entity_roots`)",
                      finding.message)

    def department(self, collections: str = "") -> dict:
        self.write("context/projects/ALPHA/status.md", "x\n")
        self.write("departments/_index.md", "# Departments\n")
        self.write("departments/SALES/box.yaml", f"name: SALES\n{collections}")
        return {"departments": {"roots": ["departments"]}}

    def test_collection_declared_in_a_marker_with_an_empty_directory(self):
        contract = self.department("collections:\n  customers:\n    shape: folder\n"
                                   "  prospects:\n    shape: file\n")
        self.write("departments/SALES/customers/_index.md", "# Customers\n")
        self.write("departments/SALES/prospects/_index.md", "# Prospects\n")
        findings = self.check(contract=contract)
        self.assertEqual(sorted(f.path for f in findings),
                         ["departments/SALES/customers", "departments/SALES/prospects"])
        for f in findings:
            self.assertIn("`departments/SALES/box.yaml` (`collections`)", f.message)

    def test_collection_declared_with_no_directory_is_a_warning(self):
        contract = self.department("collections:\n  customers:\n    shape: folder\n")
        [finding] = self.check(contract=contract)
        self.assertEqual(finding.path, "departments/SALES/customers")
        self.assertIn("has no directory", finding.message)

    def test_department_with_no_projects_is_silent(self):
        contract = self.department()
        self.assertEqual(self.check(contract=contract), [], "projects/ missing")
        os.makedirs(os.path.join(self.root, "departments", "SALES", "projects"))
        self.assertEqual(self.check(contract=contract), [], "projects/ empty")
        # apply_layout() added the existing, empty projects/ to scan_roots; it is not read as
        # a declaration of the config's own.
        self.assertIn("departments/SALES/projects", [r["path"] for r in self.config["scan_roots"]])

    def test_empty_department_root_is_a_warning(self):
        self.write("context/projects/ALPHA/status.md", "x\n")
        self.write("departments/_index.md", "# Departments\n")
        [finding] = self.check(contract={"departments": {"roots": ["departments"]}})
        self.assertEqual(finding.path, "departments")
        self.assertIn("the task contract (`departments.roots`)", finding.message)

    def test_exemption_with_a_reason_is_silent(self):
        self.write("context/projects/_index.md", "# Projects\n")
        self.config["empty_scope_exempt"] = {"context/projects": "the first project lands in Q4"}
        self.assertEqual(self.check(), [])
        self.config["empty_scope_exempt"] = {"context/projects/": "a trailing slash is the same path"}
        self.assertEqual(self.check(), [])

    def test_exemption_with_a_blank_reason_is_reported_and_the_scope_checked(self):
        self.write("context/projects/_index.md", "# Projects\n")
        for blank in ("", "   ", None):
            with self.subTest(blank=blank):
                self.config["empty_scope_exempt"] = {"context/projects": blank}
                findings = self.check()
                self.assertEqual(sorted(f.path for f in findings),
                                 ["context/projects", "lint-config.yaml"])
                [against_config] = [f for f in findings if f.path == "lint-config.yaml"]
                self.assertIn("has no reason", against_config.message)

    def test_exemption_that_exempts_nothing_is_reported(self):
        self.write("context/projects/ALPHA/status.md", "x\n")
        self.config["empty_scope_exempt"] = {
            "context/projects": "was empty once",
            "context/elsewhere": "never declared",
        }
        findings = self.check()
        self.assertEqual([f.path for f in findings], ["lint-config.yaml"] * 2)
        messages = " | ".join(f.message for f in findings)
        self.assertIn("`context/projects` on empty_scope_exempt holds an entity now", messages)
        self.assertIn("`context/elsewhere` on empty_scope_exempt is not a declared scope", messages)

    def test_exemption_holds_for_a_scope_with_no_directory(self):
        self.config["empty_scope_exempt"] = {"context/projects": "created by the first sync"}
        self.assertEqual(self.check(), [])

    def test_scoped_run_reports_only_inside_its_scope(self):
        self.write("context/projects/ALPHA/status.md", "x\n")
        self.config["file_scopes"] = [{"name": "prospects", "path": "context/prospects",
                                       "index": "_index.md"}]
        self.write("context/prospects/_index.md", "# Prospects\n")
        self.write("context/prospects-old/acme.md", "a sibling sharing the prefix\n")
        self.assertEqual(self.paths(scope="context/projects/ALPHA"), [])
        self.assertEqual(self.paths(scope="context/prospects-old"), [])
        self.assertEqual(self.paths(scope="context/prospects"), ["context/prospects"])
        self.assertEqual(self.paths(scope="context"), ["context/prospects"])
        self.assertEqual(self.paths(scope="context/prospects/_index.md"), ["context/prospects"])


class StatusColumnsClosedRowsTest(RepoFixture):
    """#16 and #17 under the task contract's `status_columns` (D6): a closed row is the mark 🟢 in the
    state cell, read by board_rows — the rule the close pass reads; without the key cell 0 equal to 🟢."""

    ROWS = ("| Contact form shipped | 🟢 DONE | `tasks/_archive/form.md` | 2026-12-04 | — |\n" * 3
            + "| 🟢 not closed | 🔴 | — | — | ACME Corp |\n")

    def setUp(self):
        super().setUp()
        self.entity = os.path.join(self.root, "context", "projects", "ALPHA")
        self.cfg = {"thresholds": {"status_closed_rows_kept": 2, "status_row_max_chars": 40}}
        self.write("context/projects/ALPHA/status.md",
                   "# Status\n\n| Topic | Status | ref | Date | Next step |\n|---|---|---|---|---|\n" + self.ROWS)

    def run_check(self, check) -> list[lint.Finding]:
        findings: list[lint.Finding] = []
        check(self.entity, self.cfg, findings)
        return findings

    def test_the_state_cell_counts_under_the_key(self):
        self.cfg["task_registry"] = {"status_columns": {"state": 1, "topic": 0, "waiting_on": 4}}
        [finding] = self.run_check(lint.check_status_closed_rows)
        self.assertIn("3 closed rows", finding.message)
        length = self.run_check(lint.check_status_row_length)
        self.assertEqual({f.check for f in length}, {"status-row-length"})
        self.assertEqual(len(length), 3, "the blocked row with 🟢 in its topic is not measured")

    def test_without_the_key_cell_0_equal_to_the_mark_as_before(self):
        self.assertEqual(self.run_check(lint.check_status_closed_rows), [])
        self.assertEqual(self.run_check(lint.check_status_row_length), [])


# --- generated regions: left out of #8, #13, #16 and #17 ------------------------------

class GeneratedRegionsTest(RepoFixture):
    """`generated_regions` names the regions a generator writes into a board."""

    BLOCK = "".join(f"| 🔴 | blocked item {i} | Vendor |\n" for i in range(10))

    def setUp(self):
        super().setUp()
        self.entity = os.path.join(self.root, "context", "projects", "ALPHA")
        self.cfg = {"thresholds": {"status_max_lines": 6}}

    def board(self, block: str) -> None:
        # Four hand-written lines, the task section, and a projected block.
        self.write("context/projects/ALPHA/status.md",
                   "# Status\n\n| Stan | Pozycja |\n|---|---|\n"
                   "<!-- AUTO:START -->\n| ⚪ | generated task |\n<!-- AUTO:END -->\n"
                   f"<!-- AUTO-BLOCK:START -->\n{block}<!-- AUTO-BLOCK:END -->\n")

    def run_check(self, check) -> list[lint.Finding]:
        findings: list[lint.Finding] = []
        check(self.entity, self.cfg, findings)
        return findings

    def test_a_configured_region_does_not_count_toward_the_size_threshold(self):
        self.board(self.BLOCK)
        self.cfg["generated_regions"] = ["AUTO", "AUTO-BLOCK"]
        self.assertEqual(self.run_check(lint.check_status_size), [])

    def test_without_the_key_only_the_task_section_is_left_out(self):
        self.board(self.BLOCK)
        [finding] = self.run_check(lint.check_status_size)
        self.assertEqual(finding.check, "status-size")
        self.assertIn("has 16 hand-written lines", finding.message)

    def test_closed_rows_in_a_configured_region_are_not_the_boards_own(self):
        self.board("| 🟢 | projected closure |\n" * 3)
        self.cfg["thresholds"]["status_closed_rows_kept"] = 2
        self.cfg["generated_regions"] = ["AUTO", "AUTO-BLOCK"]
        self.assertEqual(self.run_check(lint.check_status_closed_rows), [])
        del self.cfg["generated_regions"]
        [finding] = self.run_check(lint.check_status_closed_rows)
        self.assertEqual(finding.check, "status-closed-rows")

    def test_a_task_row_in_a_configured_region_is_not_a_manual_task(self):
        self.board("| 🟡 | projected row |\n")
        self.cfg["generated_regions"] = ["AUTO", "AUTO-BLOCK"]
        self.assertEqual(self.run_check(lint.check_manual_tasks), [])
        del self.cfg["generated_regions"]
        [finding] = self.run_check(lint.check_manual_tasks)
        self.assertIn("projected row", finding.message)

    def test_default_reads_a_board_as_before(self):
        text = "a\n<!-- AUTO:START -->\nb\n<!-- AUTO:END -->\nc\n<!-- AUTO:END -->\nd\n"
        self.assertEqual(lint.manual_lines(text), ["a", "c", "d"])
        self.assertEqual(lint.manual_lines(text, lint.generated_regions({})), ["a", "c", "d"])

    def test_a_region_ends_only_on_its_own_end_marker(self):
        text = ("a\n<!-- AUTO:START -->\n<!-- AUTO-BLOCK:START -->\nb\n<!-- AUTO-BLOCK:END -->\n"
                "c\n<!-- AUTO:END -->\nd\n")
        self.assertEqual(lint.manual_lines(text, ["AUTO", "AUTO-BLOCK"]), ["a", "d"])


class InboxCheckTest(RepoFixture):
    """#5 reports an entity's own `inbox/` whether or not anything waits in it — material
    enters through the root inbox — and nothing put down deeper, such as `archive/inbox/`."""

    def setUp(self):
        super().setUp()
        self.entity = os.path.join(self.root, "context", "projects", "ALPHA")
        self.write("context/projects/ALPHA/status.md", "# Status\n")

    def run_check(self) -> list[lint.Finding]:
        findings: list[lint.Finding] = []
        lint.check_inbox(self.entity, findings)
        return findings

    def test_an_empty_inbox_is_reported(self):
        os.makedirs(os.path.join(self.entity, "inbox"))
        [finding] = self.run_check()
        self.assertEqual((finding.level, finding.check, finding.path),
                         ("WARN", "inbox", "context/projects/ALPHA/inbox"))
        self.assertIn("repository root", finding.message)
        self.assertIn("inbox.py migrate --dry-run", finding.message)

    def test_an_inbox_holding_files_is_reported_once(self):
        self.write("context/projects/ALPHA/inbox/.gitkeep", "")
        self.write("context/projects/ALPHA/inbox/offer.pdf", "x")
        self.write("context/projects/ALPHA/inbox/folder/notes.md", "x\n")
        [finding] = self.run_check()
        self.assertEqual(finding.path, "context/projects/ALPHA/inbox")

    def test_an_inbox_put_down_in_the_archive_is_not_reported(self):
        self.write("context/projects/ALPHA/archive/inbox/2026-09-06_idea.md", "x\n")
        self.write("context/projects/ALPHA/data/inbox/stray.md", "x\n")
        self.assertEqual(self.run_check(), [])

    def test_no_inbox_reports_nothing(self):
        self.assertEqual(self.run_check(), [])


class SingleEntityTest(RepoFixture):
    """The company the task contract names: one entity, added by `apply_layout()` to a list
    of its own and never to `scan_roots`, where every folder in it would become an entity.
    Its checks in a whole run are covered in tools/tasks/test_layout.py."""

    def setUp(self):
        super().setUp()
        self.config = {"scan_roots": [], "file_scopes": [],
                       "task_registry": {"registry_path": "context/tasks", "company": "company"}}

    def tearDown(self):
        lint.NESTED_ENTITY_ROOTS.clear()
        super().tearDown()

    def test_company_is_a_single_entity_listed_once(self):
        self.write("company/status.md", "x\n")
        for _ in range(2):  # the confirmation command and the run may both expand one config
            problems, layout = lint.apply_layout(self.config)
            self.assertEqual(problems, [])
        self.assertEqual([(e["path"], e["required_files"]) for e in self.config["single_entities"]],
                         [("company", ["status.md", "catalog.md"])])
        self.assertEqual(self.config["scan_roots"], [])
        self.assertIn("company", lint.verified_bases(self.config))
        findings: list[lint.Finding] = []
        lint.check_empty_scopes(self.config, os.path.join(self.root, "c.yaml"), None, layout,
                                findings)
        self.assertEqual(findings, [])

    def test_required_files_follow_the_layout_key(self):
        self.write("company/status.md", "x\n")
        self.config["layout"] = {"company": {"required_files": ["status.md"]}}
        lint.apply_layout(self.config)
        self.assertEqual(self.config["single_entities"][0]["required_files"], ["status.md"])

    def test_no_directory_or_no_key_lists_nothing(self):
        lint.apply_layout(self.config)
        self.assertEqual(self.config["single_entities"], [])
        self.write("company/status.md", "x\n")
        del self.config["task_registry"]["company"]
        self.config.pop("single_entities")
        lint.apply_layout(self.config)
        self.assertEqual(self.config["single_entities"], [])


class ToolMentionTest(RepoFixture):
    """What check #32 counts as a tool, and as a mention — and the
    bargain over its exemptions. A tool nobody mentions is silent in a repository made from
    the template; a mention the check failed to see would be the same silence in reverse,
    a report of a tool the agent does hear of."""

    def setUp(self):
        super().setUp()
        self.config_path = os.path.join(self.root, "lint-config.yaml")
        self.config = {"tool_mentions": {
            "directory": "tools",
            "include": ["AGENTS.md", "skills/*/SKILL.md", ".claude/commands/*.md"],
        }}

    def check(self, scope: str | None = None) -> list[lint.Finding]:
        findings: list[lint.Finding] = []
        scope_abs = os.path.abspath(os.path.join(self.root, scope)) if scope else None
        lint.check_tool_mentions(self.config, self.config_path, scope_abs, findings)
        for f in findings:
            self.assertEqual((f.level, f.check), ("WARN", "tool-mention"))
        return findings

    def paths(self, **kwargs) -> list[str]:
        return sorted(f.path for f in self.check(**kwargs))

    def test_tool_named_in_a_skill_is_silent(self):
        self.write("tools/alpha/run.py", "pass\n")
        self.write("skills/use-alpha/SKILL.md", "Run `tools/py tools/alpha/run.py`.\n")
        self.assertEqual(self.check(), [])

    def test_tool_named_nowhere_is_a_warning(self):
        self.write("tools/alpha/run.py", "pass\n")
        self.write("skills/use-alpha/SKILL.md", "Run `tools/py tools/alpha/run.py`.\n")
        self.write("tools/beta/run.py", "pass\n")
        [finding] = self.check()
        self.assertEqual(finding.path, "tools/beta")
        self.assertIn("`tools/beta`", finding.message)
        self.assertIn("tool_mentions.exempt", finding.message)

    def test_mention_outside_the_included_files_does_not_count(self):
        self.write("tools/beta/run.py", "pass\n")
        self.write("tools/beta/README.md", "Run `tools/py tools/beta/run.py`.\n")
        self.write("docs/guide.md", "See tools/beta/README.md.\n")
        self.assertEqual(self.paths(), ["tools/beta"])

    def test_mention_inside_a_code_block_counts(self):
        self.write("tools/gamma/run.py", "pass\n")
        self.write(".claude/commands/gamma.md", """
            Run:

            ```bash
            tools/py tools/gamma/run.py --all
            ```
            """)
        self.assertEqual(self.check(), [])

    def test_a_file_right_in_the_folder_is_an_entry(self):
        self.write("tools/notes.yaml", "a: 1\n")
        self.assertEqual(self.paths(), ["tools/notes.yaml"])
        self.write("AGENTS.md", "Settings live in `tools/notes.yaml`.\n")
        self.assertEqual(self.check(), [])

    def test_a_longer_path_is_not_a_mention(self):
        self.write("tools/beta/run.py", "pass\n")
        self.write("AGENTS.md", "See tools/beta-old/run.py, tools/beta.py, tools/beta_2 "
                                "and mytools/beta/run.py.\n")
        self.assertEqual(self.paths(), ["tools/beta"])

    def test_a_mention_may_end_a_sentence_or_sit_in_a_longer_path(self):
        self.write("tools/alpha/run.py", "pass\n")
        self.write("tools/beta/run.py", "pass\n")
        self.write("tools/gamma/run.py", "pass\n")
        self.write("AGENTS.md", "The first is tools/alpha. The second, template/tools/beta/x.\n")
        self.write("skills/s/SKILL.md", "[gamma](../../tools/gamma/README.md)\n")
        self.assertEqual(self.check(), [])

    def test_underscore_and_dot_entries_are_skipped(self):
        self.write("tools/_vendor/yaml/__init__.py", "pass\n")
        self.write("tools/.cache/x", "x\n")
        self.write("tools/.gitignore", "*.pyc\n")
        self.assertEqual(self.check(), [])

    def test_entries_git_ignores_are_not_tools(self):
        subprocess.run(["git", "init", "-q", self.root], check=True, capture_output=True)
        self.write(".gitignore", "tools/linked/\ntools/__pycache__/\n")
        self.write("tools/linked/run.py", "pass\n")
        self.write("tools/__pycache__/run.pyc", "x\n")
        self.write("tools/beta/run.py", "pass\n")
        self.assertEqual(self.paths(), ["tools/beta"])

    def test_exempt_with_a_reason_is_silent(self):
        self.write("tools/test_entry.py", "pass\n")
        self.config["tool_mentions"]["exempt"] = {
            "tools/test_entry.py": "the tests of the entry point, not a tool"}
        self.assertEqual(self.check(), [])

    def test_exempt_without_a_reason_is_reported_and_ignored(self):
        self.write("tools/test_entry.py", "pass\n")
        self.config["tool_mentions"]["exempt"] = {"tools/test_entry.py": "  "}
        findings = self.check()
        self.assertEqual(sorted(f.path for f in findings),
                         ["lint-config.yaml", "tools/test_entry.py"])
        [config] = [f for f in findings if f.path == "lint-config.yaml"]
        self.assertIn("has no reason", config.message)

    def test_exempt_that_exempts_nothing_is_reported(self):
        self.write("tools/alpha/run.py", "pass\n")
        self.write("AGENTS.md", "Run tools/alpha/run.py.\n")
        self.config["tool_mentions"]["exempt"] = {
            "tools/alpha": "was unmentioned once",
            "tools/gone": "removed long ago",
            "tools/alpha/run.py": "not an entry of the folder",
        }
        findings = self.check()
        self.assertEqual([f.path for f in findings], ["lint-config.yaml"] * 3)
        messages = " ".join(f.message for f in findings)
        self.assertIn("`tools/alpha` on tool_mentions.exempt is mentioned", messages)
        self.assertIn("`tools/gone` on tool_mentions.exempt is not an entry", messages)
        self.assertIn("`tools/alpha/run.py` on tool_mentions.exempt is not an entry", messages)

    def test_missing_directory_is_reported_against_the_config(self):
        self.config["tool_mentions"]["directory"] = "nowhere"
        [finding] = self.check()
        self.assertEqual(finding.path, "lint-config.yaml")
        self.assertIn("`nowhere`", finding.message)

    def test_a_config_naming_nowhere_to_look_is_reported_not_run(self):
        self.write("tools/beta/run.py", "pass\n")
        self.config["tool_mentions"]["include"] = []
        [finding] = self.check()
        self.assertEqual(finding.path, "lint-config.yaml")
        self.assertIn("include", finding.message)

    def test_without_the_key_the_check_is_silent(self):
        self.write("tools/beta/run.py", "pass\n")
        del self.config["tool_mentions"]
        self.assertEqual(self.check(), [])

    def test_scoped_run_reports_only_its_entries(self):
        self.write("tools/alpha/run.py", "pass\n")
        self.write("tools/beta/run.py", "pass\n")
        self.assertEqual(self.paths(scope="tools/beta"), ["tools/beta"])
        self.assertEqual(self.paths(scope="tools/beta/run.py"), ["tools/beta"])
        self.assertEqual(self.paths(scope="skills"), [])

    def test_the_prefix_is_the_last_segment_of_the_directory(self):
        self.config["tool_mentions"] = {"directory": "template/tools",
                                        "include": ["template/AGENTS.md"]}
        self.write("template/tools/alpha/run.py", "pass\n")
        self.write("template/tools/beta/run.py", "pass\n")
        self.write("template/AGENTS.md", "Run tools/alpha/run.py.\n")
        self.assertEqual(self.paths(), ["template/tools/beta"])


# --- #33 subprocess in text mode without an encoding ---------------------------

def text_calls(source: str) -> list[lint.SubprocessCall]:
    return lint.subprocess_text_calls(textwrap.dedent(source).lstrip("\n").encode("utf-8"))


class SubprocessTextCallsTest(unittest.TestCase):
    """Which calls the reading of one file reports, and which it lets through.

    The reading is the whole check: a call it does not recognise fails in silence, and
    silence reads exactly like a call that is fine.
    """

    def test_text_true_without_an_encoding_is_reported_with_its_line(self):
        [call] = text_calls("""
            import subprocess

            out = subprocess.run(["tool", "--x"], capture_output=True, text=True)
            """)
        self.assertEqual((call.line, call.function, call.git), (3, "run", False))

    def test_universal_newlines_is_the_same_request(self):
        [call] = text_calls("""
            import subprocess
            subprocess.check_output(["tool"], universal_newlines=True)
            """)
        self.assertEqual((call.line, call.function), (2, "check_output"))

    def test_every_entry_point_that_takes_the_keywords(self):
        calls = text_calls("""
            import subprocess
            subprocess.run(["a"], text=True)
            subprocess.check_output(["a"], text=True)
            subprocess.check_call(["a"], text=True)
            subprocess.call(["a"], text=True)
            subprocess.Popen(["a"], text=True)
            subprocess.getoutput("a")
            """)
        self.assertEqual([c.function for c in calls],
                         ["run", "check_output", "check_call", "call", "Popen"])

    def test_the_module_under_an_alias_and_names_imported_from_it(self):
        calls = text_calls("""
            import subprocess as sp
            from subprocess import run, Popen as Spawn
            sp.call(["a"], text=True)
            run(["a"], text=True)
            Spawn(["a"], universal_newlines=True)
            """)
        self.assertEqual([(c.line, c.function) for c in calls],
                         [(3, "call"), (4, "run"), (5, "Popen")])

    def test_an_import_inside_a_function_counts(self):
        [call] = text_calls("""
            def listing():
                import subprocess
                return subprocess.run(["a"], text=True)
            """)
        self.assertEqual(call.line, 3)

    def test_an_encoding_of_none_or_errors_alone_is_still_the_system_code_page(self):
        calls = text_calls("""
            import subprocess
            subprocess.run(["a"], text=True, encoding=None)
            subprocess.run(["a"], text=True, errors="replace")
            """)
        self.assertEqual([c.line for c in calls], [2, 3])

    def test_any_encoding_given_is_an_explicit_choice(self):
        self.assertEqual(text_calls("""
            import subprocess
            ENCODING = "utf-8"
            subprocess.run(["a"], text=True, encoding="utf-8")
            subprocess.run(["a"], text=True, encoding=ENCODING)
            subprocess.check_output(["a"], universal_newlines=True, encoding="cp1250")
            subprocess.run(["a"], text=True, encoding=locale.getpreferredencoding())
            """), [])

    def test_calls_that_return_bytes_or_are_not_subprocess_are_not_reported(self):
        self.assertEqual(text_calls("""
            import subprocess
            import runner
            subprocess.run(["a"], capture_output=True)
            subprocess.run(["a"], text=False)
            runner.run(["a"], text=True)
            subprocess.getoutput("a")
            # subprocess.run(["a"], text=True)
            NOTE = 'subprocess.run(["a"], text=True)'
            """), [])

    def test_a_function_called_run_that_is_not_subprocesss_is_not_reported(self):
        self.assertEqual(text_calls("""
            import subprocess

            def run(cmd, text=False):
                return subprocess.Popen(cmd)

            run(["a"], text=True)
            """), [])

    def test_git_is_recognised_with_its_subcommand_past_the_options(self):
        calls = text_calls("""
            import subprocess
            subprocess.run(["git", "-C", root, "-c", "core.quotepath=off", "ls-files"], text=True)
            subprocess.run([GIT, "status", "--porcelain"], text=True)
            subprocess.run(["git", "diff", "--name-only", base], text=True)
            subprocess.run(["git", "rev-parse", "--show-toplevel"], text=True)
            subprocess.run(["git", "rev-parse", "HEAD"], text=True)
            subprocess.run(["git", "config", "user.name"], text=True)
            subprocess.run(["git", *args], text=True)
            subprocess.run("git ls-files -z", text=True)
            subprocess.run(["git"] + args, text=True)
            """)
        self.assertEqual(
            [(c.git, c.subcommand, c.paths) for c in calls],
            [(True, "ls-files", True), (True, "status", True), (True, "diff", True),
             (True, "rev-parse", True), (True, "rev-parse", False), (True, "config", False),
             (True, None, False), (True, "ls-files", True), (True, None, False)])

    def test_log_and_show_print_paths_only_when_asked_for_names(self):
        calls = text_calls("""
            import subprocess
            subprocess.run(["git", "log", "--format=%s", "-5"], text=True)
            subprocess.run(["git", "log", "--name-only", "-5"], text=True)
            subprocess.run(["git", "show", "--stat", rev], text=True)
            subprocess.run(["git", "show", f"{rev}:{path}"], text=True)
            """)
        self.assertEqual([c.paths for c in calls], [False, True, True, False])

    def test_a_command_that_is_not_git_is_not_a_git_call(self):
        [call] = text_calls("""
            import subprocess
            subprocess.run(["node", "git-hook.mjs", "ls-files"], text=True)
            """)
        self.assertEqual((call.git, call.subcommand, call.paths), (False, None, False))

    def test_a_command_held_in_a_variable_is_reported_without_a_guess(self):
        [call] = text_calls("""
            import subprocess
            cmd = ["git", "ls-files"]
            subprocess.run(cmd, text=True)
            """)
        self.assertEqual((call.git, call.paths), (False, False))

    def test_options_unpacked_into_the_call_are_reported_and_marked(self):
        [call] = text_calls("""
            import subprocess
            NO_WINDOW = {"creationflags": 0x08000000}
            subprocess.run(["git", "rev-parse", "--show-toplevel"], text=True, **NO_WINDOW)
            """)
        self.assertTrue(call.options)
        self.assertIn("**options", lint.subprocess_call_label(call))
        [plain] = text_calls("import subprocess\nsubprocess.run(['a'], text=True)\n")
        self.assertFalse(plain.options)

    def test_what_the_reading_does_not_see(self):
        """Documented gaps: a keyword held in a variable, passed by position, a wildcard import."""
        self.assertEqual(text_calls("""
            import subprocess
            AS_TEXT = True
            subprocess.run(["a"], text=AS_TEXT)
            subprocess.Popen(["a"], -1, None, None, None, None, None, False, False, None,
                             None, True)
            """), [])
        self.assertEqual(text_calls("""
            from subprocess import *
            run(["a"], text=True)
            """), [])

    def test_a_file_that_does_not_parse_is_an_error_not_a_clean_file(self):
        with self.assertRaises(SyntaxError):
            text_calls("import subprocess\nsubprocess.run(['a'], text=True\n")

    def test_a_file_that_cannot_hold_the_problem_is_not_parsed_at_all(self):
        # No `subprocess`, or no `text=True`: nothing to find, so nothing to build a tree for.
        self.assertEqual(text_calls("def broken(:\n"), [])
        self.assertEqual(text_calls("import subprocess\ndef broken(:\n"), [])

    def test_the_label_of_a_call(self):
        calls = text_calls("""
            import subprocess
            subprocess.run(["tool"], text=True)
            subprocess.run(["git", "ls-files"], text=True)
            subprocess.run(["git", "config", "x"], text=True)
            subprocess.run(["git", *args], text=True)
            """)
        self.assertEqual([lint.subprocess_call_label(c) for c in calls], [
            "`run`", "`run` [git ls-files: paths]", "`run` [git config]", "`run` [git]"])


class SubprocessEncodingTest(RepoFixture):
    """What check #33 reports from a tree, and where it looks."""

    BAD = 'import subprocess\nsubprocess.run(["git", "ls-files"], capture_output=True, text=True)\n'

    def setUp(self):
        super().setUp()
        self.config = {"subprocess_encoding": {"exclude": ["**/_vendor", "**/archive"]}}

    def check(self, scope: str | None = None) -> list[lint.Finding]:
        findings: list[lint.Finding] = []
        scope_abs = os.path.abspath(os.path.join(self.root, scope)) if scope else None
        lint.check_subprocess_encoding(self.config, scope_abs, findings)
        return findings

    def test_a_call_is_a_warning_naming_the_file_the_line_and_the_fix(self):
        self.write("tools/alpha/run.py", self.BAD)
        [finding] = self.check()
        self.assertEqual((finding.level, finding.check, finding.path),
                         ("WARN", "subprocess-encoding", "tools/alpha/run.py"))
        self.assertIn("line 2 `run` [git ls-files: paths]", finding.message)
        self.assertIn('encoding="utf-8"', finding.message)

    def test_it_is_never_an_error(self):
        self.write("tools/alpha/run.py", self.BAD)
        self.write("tools/beta/broken.py", "import subprocess\nsubprocess.run(['a'], text=True\n")
        self.assertEqual({f.level for f in self.check()}, {"WARN"})

    def test_one_finding_per_file_with_the_tail_summed_up(self):
        calls = "".join(f'subprocess.run(["tool", "{n}"], text=True)\n' for n in range(11))
        self.write("tools/alpha/many.py", "import subprocess\n" + calls)
        [finding] = self.check()
        self.assertEqual(finding.message.count("`run`"), lint.SUBPROCESS_CALLS_PER_FINDING)
        self.assertIn("(+3 more at lines 10, 11, 12)", finding.message)

    def test_a_clean_tree_is_silent(self):
        self.write("tools/alpha/run.py", self.BAD.replace("text=True", 'text=True, encoding="utf-8"'))
        self.write("tools/alpha/notes.md", self.BAD)
        self.assertEqual(self.check(), [])

    def test_a_file_that_does_not_parse_is_named_not_skipped(self):
        self.write("tools/alpha/broken.py", "import subprocess\nsubprocess.run(['a'], text=True\n")
        [finding] = self.check()
        self.assertEqual((finding.check, finding.path), ("subprocess-encoding", "tools/alpha/broken.py"))
        self.assertIn("not read", finding.message)

    def test_a_file_with_a_source_encoding_or_a_byte_order_mark_is_read(self):
        path = self.write("tools/alpha/bom.py", self.BAD)
        with open(path, "rb") as fh:
            body = fh.read()
        with open(path, "wb") as fh:
            fh.write(b"\xef\xbb\xbf" + body)
        self.assertEqual([f.path for f in self.check()], ["tools/alpha/bom.py"])

    def test_excluded_paths_are_not_read(self):
        self.write("tools/_vendor/yaml/x.py", self.BAD)
        self.write("context/projects/ALPHA/archive/old.py", self.BAD)
        self.write("tools/alpha/run.py", self.BAD)
        self.assertEqual([f.path for f in self.check()], ["tools/alpha/run.py"])

    def test_a_scoped_run_reports_only_files_under_the_scope(self):
        self.write("tools/alpha/run.py", self.BAD)
        self.write("tools/alpha-old/run.py", self.BAD)
        self.write("skills/beta/run.py", self.BAD)
        self.assertEqual([f.path for f in self.check("tools/alpha")], ["tools/alpha/run.py"])

    def test_unconfigured_check_is_silent(self):
        self.write("tools/alpha/run.py", self.BAD)
        del self.config["subprocess_encoding"]
        self.assertEqual(self.check(), [])

    def test_a_path_with_polish_letters_is_read(self):
        self.write("tools/zażółć/gęślą.py", self.BAD)
        self.assertEqual([f.path for f in self.check()], ["tools/zażółć/gęślą.py"])

    def test_in_a_git_repository_the_files_are_those_git_can_see(self):
        if shutil.which("git") is None:
            self.skipTest("git is not installed")
        subprocess.run(["git", "init", "-q", self.root], check=True)
        self.write(".gitignore", "ignored/\n")
        self.write("tools/zażółć/gęślą.py", self.BAD)
        self.write("ignored/dependency.py", self.BAD)
        self.assertEqual([f.path for f in self.check()], ["tools/zażółć/gęślą.py"])

    def test_the_template_ships_the_check_on_and_leaves_vendored_code_alone(self):
        config = lint.yaml.safe_load(lint.read_text(lint.DEFAULT_CONFIG))
        self.assertIn("**/_vendor", config["subprocess_encoding"]["exclude"])

    def test_the_run_calls_the_check(self):
        """Wired in: a whole run over a tree with the call reports it, and one without the key does not."""
        self.write("tools/alpha/run.py", self.BAD)
        config = lint.yaml.safe_load(lint.read_text(lint.DEFAULT_CONFIG))
        config["scan_roots"] = []
        config["single_entities"] = []
        config.pop("task_registry", None)
        config["subprocess_encoding"] = self.config["subprocess_encoding"]
        found = [f for f in lint.run(config, None, datetime.date(2026, 10, 10),
                                     lint.DEFAULT_CONFIG) if f.check == "subprocess-encoding"]
        self.assertEqual([f.path for f in found], ["tools/alpha/run.py"])
        del config["subprocess_encoding"]
        self.assertEqual([f for f in lint.run(config, None, datetime.date(2026, 10, 10),
                                              lint.DEFAULT_CONFIG)
                          if f.check == "subprocess-encoding"], [])


class TemplateConfigTest(RepoFixture):
    """The config the template ships: #28 on with neutral placeholders, #29 silent.

    Read from the file next to the linter, so it runs only where that file is still the
    template's own — a fresh clone, told by the example entity check #15 is gated on. A
    repository in use has made the config its own, and its content is that repository's.
    """

    def setUp(self):
        # Decided before the fixture is built: a skip raised in setUp runs no tearDown.
        self.template_root = os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(lint.__file__))))
        schema = os.path.join(self.template_root, "tools", "tasks", "schema.yaml")
        example = (lint.yaml.safe_load(lint.read_text(schema)) or {}).get(
            "template_example_entity")
        if not example or not os.path.isdir(os.path.join(self.template_root, example)):
            self.skipTest("not a fresh clone of the template")
        super().setUp()
        self.config = lint.yaml.safe_load(lint.read_text(lint.DEFAULT_CONFIG))

    def both(self) -> list[lint.Finding]:
        findings: list[lint.Finding] = []
        lint.check_station_example(self.config, lint.DEFAULT_CONFIG, None, findings)
        lint.check_identifier_in_code(self.config, lint.DEFAULT_CONFIG, None, [], findings)
        return findings

    def test_a_fresh_clone_of_the_template_is_clean(self):
        lint.REPO_ROOT = self.template_root
        self.assertEqual(self.both(), [])

    def test_the_station_example_check_is_on_and_knows_the_common_placeholders(self):
        self.assertIn(".env.example", self.config["station_example"]["files"])
        self.write("tools/alpha/.env.example", """
            ALPHA_API_KEY=key_xxxxxxxxxxxxxxxxx
            BETA_API_KEY=sk-...
            GAMMA_API_KEY=<paste the key here>
            DELTA_TOKEN=tok_live_xxx_replace_me
            EPSILON_PASSWORD=changeme
            ZETA_API_KEY=your_api_key
            """)
        self.assertEqual(self.both(), [])
        self.write("tools/beta/.env.example", f"BETA_WORKSPACE={REAL_VALUE}\n")
        self.assertEqual([(f.level, f.check, f.path) for f in self.both()],
                         [("ERROR", "station-example-value", "tools/beta/.env.example")])

    def test_the_identifier_check_ships_without_a_pattern(self):
        self.assertFalse(self.config["deployment_identifiers"]["patterns"])
        self.write("tools/alpha/sync.py", f'BASE = "{BASE_ID}"\n')
        self.assertEqual(self.both(), [])

    def test_every_reference_to_a_section_in_a_fresh_clone_lands(self):
        self.assertTrue(self.config["section_refs"]["include"])
        lint.REPO_ROOT = self.template_root
        findings: list[lint.Finding] = []
        lint.check_section_refs(self.config, None, [], findings)
        self.assertEqual(findings, [])

    def test_the_tool_mention_check_reports_only_tools_of_a_fresh_clone(self):
        self.assertTrue(self.config["tool_mentions"]["include"])
        lint.REPO_ROOT = self.template_root
        findings: list[lint.Finding] = []
        lint.check_tool_mentions(self.config, lint.DEFAULT_CONFIG, None, findings)
        for f in findings:
            # Nothing against the config: every exemption holds and every registry reads.
            self.assertEqual((f.level, f.check), ("WARN", "tool-mention"))
            self.assertRegex(f.path, r"^tools/[^/]+$")
            self.assertNotEqual(f.path, "tools/context-lint")

    def test_the_generated_regions_shipped_are_the_default(self):
        self.assertEqual(lint.generated_regions(self.config), lint.DEFAULT_GENERATED_REGIONS)

    def test_no_scope_of_a_fresh_clone_is_empty(self):
        self.assertEqual(self.config["empty_scope_exempt"], {})
        lint.REPO_ROOT = self.template_root
        config = lint.load_config(lint.DEFAULT_CONFIG)
        try:
            problems, layout = lint.apply_layout(config)
            self.assertEqual(problems, [])
            findings: list[lint.Finding] = []
            lint.check_empty_scopes(config, lint.DEFAULT_CONFIG, None, layout, findings)
        finally:
            lint.NESTED_ENTITY_ROOTS.clear()
        self.assertEqual(findings, [])



# --- #2 a phantom row of a name whose words a hyphen joins ------------------------

class PhantomIndexRowTest(RepoFixture):
    """A row in plain text naming no folder is a phantom, whether the words of the name are
    joined by `_` or by `-` (`SPRZEDAZ-ACME`, decision D826)."""

    def test_plain_rows_with_no_folder_are_phantoms(self):
        self.write("departments/_index.md", """
            # Departments

            | Department | Status |
            |---|---|
            | [SPRZEDAZ-ACME](SPRZEDAZ-ACME/status.md) | Active |
            | GHOST-ROW | Active |
            | GHOST_ROW | Active |
            """)
        entity = os.path.join(self.root, "departments", "SPRZEDAZ-ACME")
        os.makedirs(entity)
        findings = []
        lint.check_index({"path": "departments", "index": "_index.md"}, [entity], findings)
        self.assertEqual(sorted(f.message for f in findings),
                         ["phantom index row with no folder: GHOST-ROW",
                          "phantom index row with no folder: GHOST_ROW"])

    def test_a_hyphen_joins_words_only(self):
        for token in ("SPRZEDAZ-ACME", "B2B-SAAS-2", "OPS"):
            self.assertTrue(lint.ENTITY_TOKEN_RE.match(token), token)
        for token in ("SPRZEDAZ-", "SPRZEDAZ--ACME", "SPRZEDAZ-acme", "Sprzedaz-Acme"):
            self.assertIsNone(lint.ENTITY_TOKEN_RE.match(token), token)


class LocalRunTest(RepoFixture):
    """`--local` and `--repo-checks`: two parts that together make every check, for the synchronisation's check after
    a settled conflict, which runs the first per folder and the second once — `--local` keeps the checks of the scope
    itself (a file's own size and titles, its links, the scoped external checks), `--repo-checks` the checks over the
    whole repository and the external checks that name no path."""

    WHOLE = ("check_interpreter_by_name", "check_subprocess_encoding", "check_station_example",
             "check_identifier_in_code", "check_section_refs", "check_tool_mentions", "check_orphans",
             "check_dead_code_paths")
    KEPT = ("check_dead_links", "check_text_length", "check_file_size", "check_rules_size")

    def run_scoped(self, part: str, scoped: bool = True) -> tuple[dict, list[list[str]]]:
        os.makedirs(os.path.join(self.root, "dept", "A"))
        config = lint.yaml.safe_load(lint.read_text(lint.DEFAULT_CONFIG))
        config["scan_roots"] = []
        config["single_entities"] = []
        config.pop("task_registry", None)
        config["external_checks"] = [{"label": "whole", "command": ["whole-check"]},
                                     {"label": "scoped", "command": ["scoped-check"], "path": "dept/A"},
                                     {"label": "elsewhere", "command": ["elsewhere-check"], "path": "other"}]
        started: list[list[str]] = []

        def external(argv, timeout):
            started.append(argv)
            return subprocess.CompletedProcess(argv, 0, "", "")

        patches = {name: mock.patch.object(lint, name, return_value=None) for name in self.WHOLE + self.KEPT}
        mocks = {name: p.start() for name, p in patches.items()}
        self.addCleanup(lambda: [p.stop() for p in patches.values()])
        with mock.patch.object(lint, "_start_external", side_effect=external):
            lint.run(config, os.path.join(self.root, "dept", "A") if scoped else None, datetime.date(2026, 12, 6),
                     lint.DEFAULT_CONFIG, part=part)
        return mocks, started

    def test_a_local_run_leaves_out_the_checks_over_the_whole_repository(self):
        mocks, started = self.run_scoped("local")
        self.assertEqual([n for n in self.WHOLE if mocks[n].called], [])
        self.assertEqual([n for n in self.KEPT if not mocks[n].called], [])
        self.assertEqual(started, [["scoped-check"]])

    def test_a_scoped_run_without_it_still_runs_every_check(self):
        mocks, started = self.run_scoped("all")
        self.assertEqual([n for n in self.WHOLE + self.KEPT if not mocks[n].called], [])
        self.assertEqual(started, [["whole-check"], ["scoped-check"]])

    def test_the_repository_part_runs_what_the_local_part_leaves_out(self):
        """Review of 6.12.2026: `--local` alone hid ERRORs the checks over the whole repository report on a settled file
        itself (#25, #27-#30, a settled header that lost its description); the check runs this part once."""
        mocks, started = self.run_scoped("repo", scoped=False)
        self.assertEqual([n for n in self.WHOLE if not mocks[n].called], [])
        self.assertEqual([n for n in self.KEPT if mocks[n].called], [])
        self.assertEqual(started, [["whole-check"]])

    def test_the_two_parts_exclude_each_other(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            lint.main(["--local", "--repo-checks", "dept"])
        with self.assertRaises(ValueError):
            lint.run({}, None, datetime.date(2026, 12, 6), "config.yaml", part="some")

    def test_local_needs_a_path(self):
        with mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            lint.main(["--local"])

    def test_the_working_tree_is_listed_once_per_run_and_anew_outside_one(self):
        if shutil.which("git") is None:
            self.skipTest("git is not installed")
        subprocess.run(["git", "init", "-q", self.root], check=True)
        self.write("a.md", "a\n")
        self.assertEqual(lint._worktree_files(), ["a.md"])
        self.write("b.md", "b\n")
        # outside a run a check called on its own sees what was written since
        self.assertEqual(lint._worktree_files(), ["a.md", "b.md"])
        seen = []

        def during(*_args, **_kwargs):
            seen.append(lint._worktree_files())
            self.write("c.md", "c\n")
            seen.append(lint._worktree_files())
            return []
        with mock.patch.object(lint, "_run", side_effect=during):
            lint.run({}, None, datetime.date(2026, 12, 6), "config.yaml")
        self.assertEqual(seen, [["a.md", "b.md"], ["a.md", "b.md"]])   # one listing for the whole run
        self.assertFalse(lint._LISTING_KEPT)
        self.assertIsNone(lint._WORKTREE_FILES)
        self.assertEqual(lint._worktree_files(), ["a.md", "b.md", "c.md"])


if __name__ == "__main__":
    unittest.main()
