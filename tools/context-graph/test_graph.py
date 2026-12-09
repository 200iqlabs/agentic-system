"""Tests for graph.py — run with `tools/py -m unittest tools/context-graph/test_graph.py`.

Aimed at the contracts no end-to-end run can pin down: what the status line is allowed to
claim, who wins when two builds publish at once, and the places where this tool and the
linter have to answer a shared question the same way. Those are exactly the parts that
break quietly — a wrong label reads like a right one, and a lost publish looks like a
graph that is merely a little behind.
"""

import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import graph  # noqa: E402


def counts(**over):
    base = {"nodes": 10, "edges": 20, "orphans": 3, "dead": 0}
    base.update(over)
    return base


def payload(started, **over):
    blob = {"version": graph.CACHE_VERSION, "started_at": started,
            "counts": counts(), "built": "2026-01-01T00:00:00"}
    blob.update(over)
    return blob


class AgeLabelTest(unittest.TestCase):
    """The line may say when it was published. It may never say it matches the tree."""

    def test_units(self):
        self.assertEqual(graph.age_label(0), "published 0s ago")
        self.assertEqual(graph.age_label(59.9), "published 59s ago")
        self.assertEqual(graph.age_label(60), "published 1m ago")
        self.assertEqual(graph.age_label(3599), "published 59m ago")
        self.assertEqual(graph.age_label(3600), "published 1h ago")
        self.assertEqual(graph.age_label(86400 * 2), "published 2d ago")

    def test_never_claims_freshness(self):
        for seconds in (0, 5, 61, 4000, 200000):
            self.assertNotIn("fresh", graph.age_label(seconds))


class DetachReportTest(unittest.TestCase):
    """`report --detach`, the pre-commit hook's form: starts one build under the lock and returns."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.state = os.path.join(self.root, "state")
        self.config = {"state_dir": "state", "thresholds": {"build_seconds": 1}}
        self.launched = []
        self.spawn, graph.start_background_build = graph.start_background_build, (
            lambda *args: self.launched.append(args))

    def tearDown(self):
        graph.start_background_build = self.spawn
        self.tmp.cleanup()

    def test_starts_one_build_holding_the_lock_and_returns(self):
        self.assertEqual(graph.detach_report(self.config, self.root, "graph.yaml"), 0)
        self.assertEqual(len(self.launched), 1)
        config_path, root, state_dir, token = self.launched[0]
        self.assertEqual(state_dir, self.state)
        with open(graph.lock_path(self.state, graph.LOCK_NAME), encoding="ascii") as fh:
            self.assertEqual(fh.read(), token, "the build is handed the lock it holds")

    def test_a_build_already_running_is_left_to_publish(self):
        held = graph.take_lock(self.state, 300)
        self.assertIsNotNone(held)
        self.assertEqual(graph.detach_report(self.config, self.root, "graph.yaml"), 0)
        self.assertEqual(self.launched, [], "no second build while one holds the lock")

    def test_a_definition_that_will_not_load_fails_before_anything_starts(self):
        # What the pre-commit block reads as "the graph may be stale": exit 2, said at once.
        loader, graph.load_relink = graph.load_relink, lambda: None
        try:
            self.assertEqual(graph.detach_report(self.config, self.root, "graph.yaml"), 2)
        finally:
            graph.load_relink = loader
        self.assertEqual(self.launched, [])
        self.assertFalse(os.path.exists(graph.lock_path(self.state, graph.LOCK_NAME)))

    def test_main_takes_detach_on_report(self):
        config_path = os.path.join(self.root, "graph.yaml")
        with open(config_path, "w", encoding="utf-8") as fh:
            fh.write("state_dir: state\nscan_roots:\n  - context\n")
        code = graph.main(["report", "--detach", "--config", config_path, "--root", self.root])
        self.assertEqual(code, 0)
        self.assertEqual(len(self.launched), 1)
        self.assertFalse(os.path.exists(os.path.join(self.state, "report.md")),
                         "nothing is built in the calling process")


class LineAnswerTest(unittest.TestCase):
    """What the one-line form prints, against a state directory it never has to build."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.state = os.path.join(self.root, "state")
        os.makedirs(self.state)
        self.config_path = os.path.join(self.root, "graph.yaml")
        with open(self.config_path, "w", encoding="utf-8") as fh:
            fh.write("scan_roots:\n  - context\n")
        self.config = {"state_dir": "state", "scan_roots": ["context"],
                       "thresholds": {"build_seconds": 1, "line_max_age_seconds": 3600}}
        self.write_state()
        # No detached build from a test: it would outlive the assertion, hold the
        # temporary directory open, and go looking for a knowledge base that is not there.
        # What the test wants to know is whether one was asked for.
        self.launched = []
        self.spawn, graph.start_background_build = graph.start_background_build, (
            lambda *args: self.launched.append(args))

    def tearDown(self):
        graph.start_background_build = self.spawn
        self.tmp.cleanup()

    def write_state(self, config_fp=None):
        """A published graph and a cache the current process would accept."""
        fingerprint = (config_fp if config_fp is not None
                       else graph.config_fingerprint(self.config, self.root,
                                                     self.config_path))
        with open(os.path.join(self.state, "graph.json"), "w", encoding="utf-8") as fh:
            json.dump(payload(time.time(), config=fingerprint), fh)
        with open(os.path.join(self.state, "cache.json"), "w", encoding="utf-8") as fh:
            json.dump({"version": graph.CACHE_VERSION,
                       "relink": graph.relink_fingerprint(), "files": {}}, fh)

    def line(self):
        from io import StringIO
        held, sys.stdout = sys.stdout, StringIO()
        try:
            graph.line_answer(self.config, self.root, self.config_path)
            return sys.stdout.getvalue().strip()
        finally:
            sys.stdout = held

    def test_inside_the_window_reports_an_age(self):
        line = self.line()
        self.assertIn("published", line)
        self.assertNotIn("fresh", line)
        self.assertNotIn("rebuilding", line)
        self.assertEqual(self.launched, [])   # nothing to rebuild, nothing started

    def test_outside_the_window_says_rebuilding(self):
        self.config["thresholds"]["line_max_age_seconds"] = 0
        self.assertIn("rebuilding", self.line())
        self.assertEqual(len(self.launched), 1)

    def test_a_changed_config_is_cold_however_recent(self):
        """The counts were just published — and under a configuration that has changed."""
        self.write_state(config_fp="written-under-something-else")
        line = self.line()
        self.assertIn("rebuilding", line)
        self.assertNotIn("published", line)
        self.assertEqual(len(self.launched), 1)

    def test_numbers_survive_either_way(self):
        self.assertIn("10 nodes", self.line())


class PublishTest(unittest.TestCase):
    """A slower build must not lay its older view over a newer one."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = os.path.join(self.tmp.name, "state")
        os.makedirs(self.state)
        self.path = os.path.join(self.state, "graph.json")

    def tearDown(self):
        self.tmp.cleanup()

    def published(self):
        with open(self.path, "r", encoding="utf-8") as fh:
            return json.load(fh)

    def test_later_start_wins_whatever_the_order(self):
        graph.publish(self.state, 200.0, payload(200.0, counts=counts(nodes=2)))
        graph.publish(self.state, 100.0, payload(100.0, counts=counts(nodes=1)))
        self.assertEqual(self.published()["started_at"], 200.0)

    def test_a_newer_build_still_replaces_an_older_one(self):
        graph.publish(self.state, 100.0, payload(100.0))
        graph.publish(self.state, 200.0, payload(200.0))
        self.assertEqual(self.published()["started_at"], 200.0)

    def test_the_claim_is_given_back(self):
        graph.publish(self.state, 100.0, payload(100.0))
        self.assertFalse(os.path.exists(
            graph.lock_path(self.state, graph.PUBLISH_LOCK_NAME)))

    def test_a_held_claim_yields_rather_than_racing(self):
        """Waiting is bounded, and what follows the wait is giving up, not going unclaimed.

        The holder of the claim is a publish in flight, so the file gets written either
        way; writing it here too would be the read-and-write pair running with nothing
        ordering it against theirs — the stale overwrite the claim exists to prevent.
        """
        graph.PUBLISH_WAIT, held = 0.1, graph.PUBLISH_WAIT
        token = graph.take_lock(self.state, 300, graph.PUBLISH_LOCK_NAME)
        try:
            graph.publish(self.state, 100.0, payload(100.0))
            self.assertFalse(os.path.exists(self.path))
        finally:
            graph.PUBLISH_WAIT = held
            graph.drop_lock(self.state, token, graph.PUBLISH_LOCK_NAME)

    def test_two_locks_are_two_locks(self):
        """Publishing must not be blocked by the build claim, or a `map` could never publish."""
        build = graph.take_lock(self.state, 300)
        try:
            self.assertIsNotNone(
                graph.take_lock(self.state, 300, graph.PUBLISH_LOCK_NAME))
        finally:
            graph.drop_lock(self.state, build)


class ExemptTest(unittest.TestCase):
    """The orphan exemption, which the linter reads through this very function."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.rules = {"self_index_marker": "_index.md", "exclude_dirs": ["archive"],
                      "entity_scopes": ["context/projects"]}

    def tearDown(self):
        self.tmp.cleanup()

    def touch(self, rel):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w", encoding="utf-8").close()

    def test_a_marker_file_exempts_the_subtree(self):
        self.touch("context/projects/ALPHA/data/runs/_index.md")
        self.assertTrue(graph.exempt(self.root,
                                     "context/projects/ALPHA/data/runs/one.md", self.rules))

    def test_a_directory_named_like_the_marker_exempts_nothing(self):
        """`isfile`, not `exists` — the linter looks the marker up among file names."""
        os.makedirs(os.path.join(self.root,
                                 "context/projects/ALPHA/data/runs/_index.md"))
        self.assertFalse(graph.exempt(self.root,
                                      "context/projects/ALPHA/data/runs/one.md", self.rules))

    def test_a_scope_level_index_exempts_nothing(self):
        self.touch("context/projects/_index.md")
        self.assertFalse(graph.exempt(self.root,
                                      "context/projects/ALPHA/data/one.md", self.rules))

    def test_an_excluded_directory_is_exempt(self):
        self.assertTrue(graph.exempt(self.root,
                                     "context/projects/ALPHA/archive/one.md", self.rules))

    def test_a_structural_file_at_the_entity_root_is_exempt(self):
        """The Index Protocol reaches it by name, so no inbound link is no finding."""
        rules = dict(self.rules, structural_files=["status.md", "catalog.md"])
        self.assertTrue(graph.exempt(self.root, "context/projects/ALPHA/catalog.md", rules))

    def test_a_structural_name_below_the_entity_root_is_not_exempt(self):
        rules = dict(self.rules, structural_files=["status.md", "catalog.md"])
        self.assertFalse(graph.exempt(self.root,
                                      "context/projects/ALPHA/data/catalog.md", rules))

    def test_any_other_file_at_the_entity_root_is_not_exempt(self):
        rules = dict(self.rules, structural_files=["status.md", "catalog.md"])
        self.assertFalse(graph.exempt(self.root, "context/projects/ALPHA/notes.md", rules))

    def test_no_structural_files_declared_exempts_no_anchor(self):
        self.assertFalse(graph.exempt(self.root,
                                      "context/projects/ALPHA/catalog.md", self.rules))

    def test_the_scope_index_itself_is_exempt(self):
        self.assertTrue(graph.exempt(self.root, "context/projects/_index.md", self.rules))

    def test_an_index_outside_every_scope_is_not_exempt(self):
        self.assertFalse(graph.exempt(self.root, "context/operations/_index.md", self.rules))

    def test_a_single_entity_keeps_its_anchors_and_nothing_else(self):
        """The company: an entity root of its own, not a scope — its folders are files'."""
        rules = dict(self.rules, structural_files=["status.md", "catalog.md"],
                     entities=["company"])
        self.assertTrue(graph.exempt(self.root, "company/status.md", rules))
        self.assertTrue(graph.exempt(self.root, "company/catalog.md", rules))
        self.assertFalse(graph.exempt(self.root, "company/brand/catalog.md", rules))
        self.assertFalse(graph.exempt(self.root, "company/notes.md", rules))
        self.touch("company/meetings/_index.md")
        self.assertTrue(graph.exempt(self.root, "company/meetings/one.md", rules))


class EntityOfTest(unittest.TestCase):
    def test_the_deepest_root_names_the_entity(self):
        scopes = ["departments", "departments/SALES/projects"]
        self.assertEqual(graph.entity_of("departments/SALES/projects/FAIR/data/x.md", scopes),
                         ("FAIR", "departments/SALES/projects/FAIR"))
        self.assertEqual(graph.entity_of("departments/SALES/projects/x.md", scopes),
                         ("SALES", "departments/SALES"))
        self.assertEqual(graph.entity_of("company/brand/x.md", scopes, ["company"]),
                         ("company", "company"))
        self.assertIsNone(graph.entity_of("company/x.md", scopes))
        self.assertIsNone(graph.entity_of("company", scopes, ["company"]))


class ResolveRulesTest(unittest.TestCase):
    """The exemption rule is borrowed from the linter's config, not restated."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def lint(self, text):
        with open(os.path.join(self.root, "lint.yaml"), "w", encoding="utf-8") as fh:
            fh.write(text)
        return graph.resolve_rules({"lint_config": "lint.yaml",
                                    "structural_files": ["fallback.md"]}, self.root)

    def test_structural_files_come_from_the_linter(self):
        rules = self.lint("structural_files:\n  - status.md\n  - catalog.md\n")
        self.assertEqual(rules["structural_files"], ["status.md", "catalog.md"])

    def test_an_explicitly_empty_list_is_honoured(self):
        rules = self.lint("structural_files: []\n")
        self.assertEqual(rules["structural_files"], [])

    def test_the_inline_fallback_holds_when_the_linter_is_silent(self):
        rules = self.lint("self_index_marker: _index.md\n")
        self.assertEqual(rules["structural_files"], ["fallback.md"])


class ConfigFingerprintTest(unittest.TestCase):
    """What the published counts were computed under, so a stale one can be spotted."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.graph_config = os.path.join(self.root, "graph.yaml")
        with open(self.graph_config, "w", encoding="utf-8") as fh:
            fh.write("scan_roots:\n  - context\n")
        self.lint_config = os.path.join(self.root, "lint.yaml")
        with open(self.lint_config, "w", encoding="utf-8") as fh:
            fh.write("self_index_marker: _index.md\n")
        self.config = {"lint_config": "lint.yaml"}

    def tearDown(self):
        self.tmp.cleanup()

    def fingerprint(self):
        return graph.config_fingerprint(self.config, self.root, self.graph_config)

    def test_stable_while_nothing_changes(self):
        self.assertEqual(self.fingerprint(), self.fingerprint())

    def test_moves_when_the_graph_config_changes(self):
        before = self.fingerprint()
        with open(self.graph_config, "a", encoding="utf-8") as fh:
            fh.write("  - outputs\n")
        self.assertNotEqual(before, self.fingerprint())

    def test_moves_when_the_borrowed_lint_config_changes(self):
        """The exemption rule lives there, and it moves every orphan count."""
        before = self.fingerprint()
        with open(self.lint_config, "w", encoding="utf-8") as fh:
            fh.write("self_index_marker: index.md\n")
        self.assertNotEqual(before, self.fingerprint())


import code_paths  # noqa: E402

ROOTS = ("context", "departments")


def paths(text, rel="tools/x.py"):
    """The first reading of every path found — what a reader would call the path."""
    return [readings[0] for _line, readings in code_paths.extract(text, rel, ROOTS)]


class CodePathsTest(unittest.TestCase):
    """What counts as a path written in code. Each case is one a real script carries."""

    def test_a_python_literal_is_a_path(self):
        self.assertEqual(paths('RULES = "context/finances/rules.yaml"\n'),
                         ["context/finances/rules.yaml"])

    def test_docstrings_and_comments_are_not(self):
        text = ('"""Reads context/a.md."""\n'
                "def f():\n"
                '    """And context/b.md."""\n'
                "    return 1  # context/c.md\n")
        self.assertEqual(paths(text), [])

    def test_prose_in_a_python_string_is_not(self):
        """An error message naming the file to fix is not the code opening it."""
        self.assertEqual(paths('print("fix it in context/company/people.yaml")\n'), [])

    def test_a_path_spelled_from_parts(self):
        text = ('A = ROOT / "context" / "company" / "people.yaml"\n'
                'B = os.path.join(ROOT, "context", "tasks")\n'
                'C = Path("departments", "SALES", "state")\n'
                'D = Path("context") / "company" / "team.md"\n')
        self.assertEqual(paths(text), ["context/company/people.yaml", "context/tasks",
                                       "departments/SALES/state", "context/company/team.md"])

    def test_a_root_spelled_at_run_time_then_the_path(self):
        self.assertEqual(paths('P = f"{ROOT}/context/a.md"\n'), ["context/a.md"])

    def test_the_prefix_of_a_built_path_is_not_a_path(self):
        text = ('A = f"context/{name}/status.md"\n'
                'B = "context/tasks/_review-" + month\n'
                'C = "context/%s/status.md" % name\n'
                'D = "context/{}/x.md".format(name)\n'
                'E = "context/**/tasks/*.md"\n')
        self.assertEqual(paths(text), [])

    def test_the_bare_root_is_not_a_path(self):
        self.assertEqual(paths('ROOTS = ["context", "departments"]\n'), [])

    def test_hidden_entries_are_tool_state(self):
        self.assertEqual(paths('S = "context/.graph"\nE = "departments/X/.env"\n'), [])

    def test_the_line_marker_takes_a_literal_out(self):
        text = 'OLD = "context/acme/"  # context-graph: ignore\nNEW = "context/tasks"\n'
        self.assertEqual(paths(text), ["context/tasks"])

    def test_shell(self):
        text = ('# reads context/commented.md\n'
                'HTML="$PWD/context/projects/M/data/k.html"\n'
                'CFG="${ROOT}/context/k.config.js"\n'
                'OUT="context/tasks/_review-$MONTH.md"\n'
                'cat "/context/absolute.md"\n')
        self.assertEqual(paths(text, "tools/x.sh"),
                         ["context/projects/M/data/k.html", "context/k.config.js"])

    def test_powershell(self):
        text = ("<# context/in-a-block.md #>\n"
                "$F = Join-Path $RepoRoot 'context\\tasks'\n"
                "$G = \"$RepoRoot\\context\\tasks\\_review-$Month.md\"\n")
        self.assertEqual(paths(text, "tools/x.ps1"), ["context/tasks"])

    def test_javascript(self):
        text = ("// context/commented.md\n"
                "/* context/block.md */\n"
                "const BASE = join(REPO, 'context/projects/M/data');\n"
                "const URL = 'https://example.com/context/x';\n")
        self.assertEqual(paths(text, "tools/x.mjs"), ["context/projects/M/data"])

    def test_a_directory_name_with_a_space_is_a_later_reading(self):
        found = code_paths.extract('cat "departments/S/data/Baza kontaktów/AGENTS.md"\n',
                                   "tools/x.sh", ROOTS)
        self.assertEqual(found[0][1][0], "departments/S/data/Baza")
        self.assertIn("departments/S/data/Baza kontaktów/AGENTS.md", found[0][1])

    def test_a_python_file_that_does_not_parse_is_read_as_text(self):
        self.assertEqual(paths('print "x"\nP = "context/a.md"  # old\n'), ["context/a.md"])

    def test_the_line_is_the_line_of_the_path(self):
        found = code_paths.extract('\n\nA = "context/a.md"\n', "tools/x.py", ROOTS)
        self.assertEqual(found[0][0], 3)

    def test_test_files(self):
        for rel in ("tools/x/test_x.py", "tools/x/x_test.py", "tools/x/tests/run.py",
                    "tools/x/conftest.py", "tools/x/a.test.mjs", "tools/x/A.Tests.ps1"):
            self.assertTrue(code_paths.is_test(rel), rel)
        for rel in ("tools/x/x.py", "tools/testing/run.py", "tools/x/latest.py"):
            self.assertFalse(code_paths.is_test(rel), rel)


class CodeEdgesTest(unittest.TestCase):
    """The second kind of edge end to end, over a repository built from nothing.

    The case the task was written for is the last one: a file a script reads is moved,
    and the graph has to have said so before the move — and has to say so after it.
    """

    SCRIPT = ('import os\n'
              'RULES = "context/finances/rules.yaml"\n'
              'NOTE = "context/projects/A/data/read-by-script.md"\n'
              'TASKS = ROOT / "context" / "tasks"\n'
              'GONE = "context/projects/A/data/never-written.md"\n'
              'OUT = "context/projects/A/generated/report.csv"\n')

    def setUp(self):
        import subprocess
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        files = {
            "context/finances/rules.yaml": "a: 1\n",
            "context/tasks/_index.md": "# tasks\n",
            "context/projects/A/status.md": "[data](data/linked.md)\n",
            "context/projects/A/data/linked.md": "x\n",
            "context/projects/A/data/read-by-script.md": "x\n",
            "context/projects/A/data/nobody.md": "x\n",
            "tools/gen.py": self.SCRIPT,
            # A fixture: its paths describe a temporary tree, not this one.
            "tools/test_gen.py": 'P = "context/projects/FIXTURE/status.md"\n',
            # Code put down is a record of the day it was put down.
            "context/projects/A/archive/old.py": 'P = "context/projects/A/data/old.md"\n',
            ".gitignore": "context/projects/A/generated/\n.graph/\n",
            # A template carried in a subdirectory: its script names a file in its own
            # tree through a base computed from where the script lies.
            "tpl/context/_template.md": "x\n",
            "tpl/skills/new/scripts/new.py":
                'T = Path(__file__).resolve().parents[3] / "context" / "_template.md"\n',
        }
        for rel, text in files.items():
            path = os.path.join(self.root, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
        for args in (["init", "-q"], ["add", "-A"]):
            subprocess.run(["git", "-C", self.root, *args], check=True,
                           capture_output=True)
        self.config = {"scan_roots": ["context"], "state_dir": ".graph",
                       "entity_scopes": ["context/projects"],
                       "structural_files": ["status.md"]}

    def tearDown(self):
        self.tmp.cleanup()

    def build(self):
        return graph.build(self.config, self.root, persist=False)

    def links(self, state, target):
        from io import StringIO
        held, sys.stdout = sys.stdout, StringIO()
        try:
            graph.cmd_links(state, os.path.join(self.root, target))
            return sys.stdout.getvalue()
        finally:
            sys.stdout = held

    def test_edges_carry_their_type(self):
        state = self.build()
        out = state["graph"]["out"]["tools/gen.py"]
        self.assertEqual(sorted((t, k) for t, _l, k in out), [
            ("context/finances/rules.yaml", graph.EDGE_CODE),
            ("context/projects/A/data/read-by-script.md", graph.EDGE_CODE),
            ("context/tasks", graph.EDGE_CODE)])
        self.assertEqual(state["edges"], 1)          # links only, as the count always was
        self.assertEqual(state["code_refs"], 4)      # these three and the template's one

    def test_a_file_read_by_a_script_is_not_an_orphan(self):
        state = self.build()
        self.assertNotIn("context/projects/A/data/read-by-script.md", state["orphans"])
        self.assertIn("context/projects/A/data/nobody.md", state["orphans"])

    def test_dead_paths_in_code(self):
        """Ignored output, a fixture and code put down are not dead; a missing file is."""
        state = self.build()
        self.assertEqual(state["dead_code"], [
            {"path": "tools/gen.py", "line": 5,
             "target": "context/projects/A/data/never-written.md"}])
        self.assertNotIn("tools/test_gen.py", state["code_sources"])

    def test_the_move_is_announced_before_and_reported_after(self):
        before = self.links(self.build(), "context/finances/rules.yaml")
        self.assertIn("<- tools/gen.py:2 (path-reference)", before)
        folder = self.links(self.build(), "context/finances")
        self.assertIn("<- tools/gen.py:2 (path-reference -> context/finances/rules.yaml)",
                      folder)
        os.rename(os.path.join(self.root, "context/finances"),
                  os.path.join(self.root, "context/money"))
        state = self.build()
        self.assertIn({"path": "tools/gen.py", "line": 2,
                       "target": "context/finances/rules.yaml"}, state["dead_code"])
        after = self.links(state, "context/finances")
        self.assertIn("x  tools/gen.py:2 -> context/finances/rules.yaml", after)

    def test_a_base_above_the_script_is_a_later_reading(self):
        state = self.build()
        self.assertEqual(state["graph"]["out"]["tpl/skills/new/scripts/new.py"],
                         [("tpl/context/_template.md", 1, graph.EDGE_CODE)])
        self.assertFalse(any(d["path"].startswith("tpl/") for d in state["dead_code"]))

    def test_a_script_lists_what_it_names(self):
        text = self.links(self.build(), "tools/gen.py")
        self.assertIn("-> context/tasks (line 4, path-reference)", text)
        self.assertIn("x  context/projects/A/data/never-written.md (line 5)", text)

    def test_the_line_shows_dead_code_paths_only_when_there_are_some(self):
        self.assertNotIn("dead code paths", graph.line_from_counts(counts(), "x"))
        self.assertIn("· 2 dead code paths ·",
                      graph.line_from_counts(counts(dead_code=2), "x"))


class SourcesHeaderTest(unittest.TestCase):
    """A note's `zrodla` header points at its originals, and the graph reads it through
    relink's definition of a link: an original kept is an edge into it, one moved away is
    a dead link the linter reports, and an intake reference is not a path at all."""

    NOTE = "context/projects/A/data/findings.md"
    KEPT = "context/projects/A/archive/2026-10-09-transcript.md"

    def setUp(self):
        import subprocess
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        files = {
            "context/projects/A/status.md": "[findings](data/findings.md)\n",
            self.KEPT: "transcript\n",
            self.NOTE: ("---\nzrodla:\n"
                        f"  - {self.KEPT}\n"
                        "  - context/projects/A/archive/moved-away.md\n"
                        "  - przyjecie:EV-20261009T101500.000Z-alice-k3x9\n"
                        "---\n\nWhat the call settled.\n"),
        }
        for rel, text in files.items():
            path = os.path.join(self.root, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
        for args in (["init", "-q"], ["add", "-A"]):
            subprocess.run(["git", "-C", self.root, *args], check=True,
                           capture_output=True)
        self.config = {"scan_roots": ["context"], "state_dir": ".graph",
                       "entity_scopes": ["context/projects"],
                       "structural_files": ["status.md"]}

    def tearDown(self):
        self.tmp.cleanup()

    def test_an_original_is_an_edge_and_a_moved_one_is_dead(self):
        state = graph.build(self.config, self.root, persist=False)
        self.assertEqual(state["graph"]["in"][self.KEPT], [(self.NOTE, 3, graph.EDGE_LINK)])
        self.assertEqual([(d["path"], d["line"], d["target"]) for d in state["graph"]["dead"]],
                         [(self.NOTE, 4, "context/projects/A/archive/moved-away.md")])


class FoldedRowTest(unittest.TestCase):
    """A catalog over its size limit lists a subdirectory as one row (tools/catalog/); the
    row stands for the rows it replaced, so its files are reached from the catalog exactly as
    before the fold — the generator says which folders fold, never a rule of the graph."""

    ENTITY = "context/projects/ALFA"
    CATALOG = ("# ALFA\n\nNotatki: [notes](notes/).\n\n"
               "<!-- AUTO-CATALOG:START data -->\n<!-- AUTO-CATALOG:END -->\n")

    def setUp(self):
        import subprocess
        import yaml
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.realpath(self.tmp.name)
        repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        with open(os.path.join(repo, "tools", "tasks", "schema.yaml"), encoding="utf-8") as fh:
            schema = yaml.safe_load(fh)
        schema["entity_roots"] = ["context/projects"]
        schema.pop("departments", None)
        schema.pop("company", None)
        lint_config = {"catalog_exclude_dirs": ["archive", "tasks", "deliverables"],
                       "self_index_marker": "_index.md",
                       "structural_files": ["status.md", "catalog.md", "README.md"],
                       "file_size": "tools/context-lint/file_size.yaml"}
        self.write("tools/tasks/schema.yaml", yaml.safe_dump(schema, allow_unicode=True))
        self.write("tools/context-lint/config.yaml", yaml.safe_dump(lint_config))
        self.write("tools/catalog/config.yaml", yaml.safe_dump({
            "lint_config": "tools/context-lint/config.yaml", "task_schema": "tools/tasks/schema.yaml",
            "listed_dirs": ["data", "deliverables"], "size_kind": "catalog"}))
        self.limit(100)
        self.write(f"{self.ENTITY}/status.md", "# Status\n")
        self.write(f"{self.ENTITY}/catalog.md", self.CATALOG)
        long = "Opis pliku, który ma kilkadziesiąt znaków, żeby folder ważył w katalogu"
        self.doc("data/korzen.md", "Plik w samym katalogu sekcji.")
        for n in range(4):
            self.doc(f"data/duzy/plik-{n}.md", f"{long} {n}.")
        self.doc("notes/n.md", "Notatka spoza katalogów listowanych.")
        self.write(".gitignore", ".graph/\n")
        for args in (["init", "-q"], ["add", "-A"]):
            subprocess.run(["git", "-C", self.root, *args], check=True, capture_output=True)
        self.config = {"scan_roots": ["context"], "state_dir": ".graph",
                       "entity_scopes": ["context/projects"], "self_index_marker": "_index.md",
                       "exclude_dirs": lint_config["catalog_exclude_dirs"],
                       "structural_files": lint_config["structural_files"]}

    def write(self, rel, text):
        path = os.path.join(self.root, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)

    def doc(self, rel, description):
        self.write(f"{self.ENTITY}/{rel}", f"---\ndescription: {description}\n---\n\nTreść.\n")

    def limit(self, max_bytes):
        import yaml
        self.write("tools/context-lint/file_size.yaml", yaml.safe_dump({
            "warn_at": 0.9, "clean_to": 0.7,
            "kinds": [{"id": "catalog", "files": ["**/catalog.md"], "max": max_bytes,
                       "reason": "r", "cleanup": "c"}]}))

    def generate(self):
        import contextlib
        import io
        catalog_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "catalog")
        sys.path.insert(0, catalog_dir)
        try:
            import catalog
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(catalog.main(["--root", self.root, "generate", "--entity", self.ENTITY]), 0)
        finally:
            sys.path.remove(catalog_dir)

    def build(self):
        return graph.build(self.config, self.root, persist=False)

    def files(self):
        return [f"{self.ENTITY}/data/duzy/plik-{n}.md" for n in range(4)]

    def test_the_files_of_a_folded_folder_are_reached_from_the_catalog(self):
        self.generate()
        with open(os.path.join(self.root, self.ENTITY, "catalog.md"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("(data/duzy/)", text)
        self.assertNotIn("plik-0.md", text)
        state = self.build()
        for rel in self.files():
            self.assertNotIn(rel, state["orphans"])
            self.assertEqual([src for src, _line, kind in state["graph"]["in"][rel]],
                             [f"{self.ENTITY}/catalog.md"])
        # A link to a folder the generator does not fold still reaches nothing.
        self.assertIn(f"{self.ENTITY}/notes/n.md", state["orphans"])

    def test_the_same_edges_as_the_rows_before_the_fold(self):
        self.limit(10 ** 6)
        self.generate()
        before = self.build()
        self.limit(100)
        self.generate()
        after = self.build()
        self.assertEqual(sorted(before["orphans"]), sorted(after["orphans"]))
        self.assertEqual(before["edges"], after["edges"])
        for rel in self.files():
            self.assertEqual([s for s, _l, _k in before["graph"]["in"][rel]],
                             [s for s, _l, _k in after["graph"]["in"][rel]])

    def test_a_folder_row_the_catalog_lacks_reaches_nothing(self):
        self.generate()
        path = os.path.join(self.root, self.ENTITY, "catalog.md")
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        self.write(f"{self.ENTITY}/catalog.md", text.replace("- [`duzy/`](data/duzy/)\n", ""))
        state = self.build()
        for rel in self.files():
            self.assertIn(rel, state["orphans"])


if __name__ == "__main__":
    unittest.main()
