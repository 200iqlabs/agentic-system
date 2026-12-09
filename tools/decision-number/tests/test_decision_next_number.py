"""Tests of the tool of decision numbers — on throwaway git repositories with a fictional register.

Run: tools/py -m unittest tools/decision-number/tests/test_decision_next_number.py

Each repository is laid out as this one: the tool's folder in `tools/decision-number/`, the sync tool's
`counters.py` and `common.py` in `tools/sync-git/` beside a fictional declaration of numbered registers, the template's
bundled YAML library; the fictional register `context/projects/EXAMPLE/data/
decision-register.md` holds decision rows `| D<n> |` and rule rows `| R<n> |`. An "upstream" repository stands in for
origin: a clone of it has `refs/remotes/origin/master`, and a commit made upstream and fetched is a number taken on
another station. Every test names master as the main branch through DEPLOYMENT_MAIN_BRANCH, never through a file. The tests run the script in a throwaway repository.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
TOOL = HERE.parent                                   # tools/decision-number
REPO = TOOL.parents[1]

sys.path.insert(0, str(TOOL))
class server:  # noqa: N801 — the git environment the script runs under
    @staticmethod
    def git_env() -> dict:
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env["GIT_OPTIONAL_LOCKS"] = "0"
        return env
import decision_number  # noqa: E402
import yaml  # noqa: E402  — the template's bundled library, on the path the script put there

REG = "context/projects/EXAMPLE/data/decision-register.md"
MARK = "ROW-TEXT-MARKER"
SCRIPT = "tools/decision-number/decision_number.py"
COPIED = ["tools/sync-git/counters.py", "tools/sync-git/common.py",
          "tools/deployment/deployment.py"]                  # the reader alone: no main branch in a fixture's file
MAIN_BRANCH_ENV = "DEPLOYMENT_MAIN_BRANCH"
DECLARATION = r"""# A fictional declaration of numbered registers, as tools/sync-git/config.yaml.
exclude: []
counters:
  - name: decyzje
    registry: context/projects/EXAMPLE/data/decision-register.md
    entry: '^\|\s*D(?P<num>\d+)\s*\|'
    reference: '\bD(?P<num>\d+)\b'
  - name: reguly-rejestru-decyzji
    registry: context/projects/EXAMPLE/data/decision-register.md
    entry: '^\|\s*R(?P<num>\d+)\s*\|'
    reference: '\bR(?P<num>\d+)\b'
  - name: sprawdzenia-lintera
    registry: tools/context-lint/README.md
    entry: '^\|\s*(?P<num>\d+)\s*\|\s*`(?P<key>[a-z0-9-]+)`'
    reference: '#(?P<num>\d+)\b'
"""


def register(decisions, rules=(1, 2)) -> str:
    lines = ["# EXAMPLE — decision register (fictional)", "",
             "Prose that names D999 and R999 is not a row; neither is a number in another column.", "",
             "| Nr | Data | Treść |", "|---|---|---|", "| See | D998 | R998 |"]
    lines += [f"| R{n} | 2026-01-02 | A fictional rule {n}. {MARK} |" for n in rules]
    lines += [f"| D{n} | 2026-01-02 | A fictional decision {n}. {MARK} |" for n in decisions]
    return "\n".join(lines) + "\n"


def git_env() -> dict:
    return {**server.git_env(), "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}


def git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, check=check, capture_output=True, text=True, encoding="utf-8", env=git_env())


def commit(repo: Path, message: str) -> None:
    git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@example.invalid", "-c", "user.name=t", "-c", "commit.gpgsign=false",
        "-c", "core.hooksPath=.no-hooks", "commit", "-q", "-m", message)


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")       # the bytes the tests measure, on every station


def missing_blob(repo: Path, spec: str) -> bool:
    """Whether the object is absent from this clone — asked with every transport refused, so asking downloads
    nothing, on any git version."""
    r = git(repo, "-c", "protocol.allow=never", "-c", "protocol.file.allow=never", "cat-file", "-e", spec,
            check=False)
    return r.returncode != 0


class Fixture(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name).resolve()
        # The fixtures' origin is on master: named here, for the script and for the calls in this process, so that
        # no test depends on the main branch in the repository's deployment.yaml or in the shell.
        patched = mock.patch.dict(os.environ, {MAIN_BRANCH_ENV: "master"})
        patched.start()
        self.addCleanup(patched.stop)
        self.env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PYTHON")}

    def upstream(self, decisions=range(1, 6), rules=(1, 2), declaration: str = DECLARATION,
                 registry: str | None = None) -> Path:
        root = self.base / "upstream"
        for rel in COPIED:
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / rel, root / rel)
        shutil.copytree(TOOL, root / "tools/decision-number",
                        ignore=shutil.ignore_patterns("__pycache__", "tests"))
        shutil.copytree(REPO / "tools/_vendor/yaml", root / "tools/_vendor/yaml",
                        ignore=shutil.ignore_patterns("__pycache__"))
        write(root / "tools/sync-git/config.yaml", declaration)
        write(root / REG, register(decisions, rules))
        write(root / ".gitignore", "__pycache__/\n")
        git(root, "init", "-q", "-b", "master")
        git(root, "config", "uploadpack.allowFilter", "true")
        commit(root, "fixture")
        return root

    def clone(self, upstream: Path, partial: bool = False) -> Path:
        work = self.base / "work"
        if partial:
            git(self.base, "clone", "-q", "--filter=blob:none", upstream.as_uri(), str(work))
        else:
            git(self.base, "clone", "-q", str(upstream), str(work))
        return work

    def advance(self, upstream: Path, work: Path, decisions, rules=(1, 2)) -> None:
        """Another station takes numbers and pushes; this one fetches."""
        write(upstream / REG, register(decisions, rules))
        commit(upstream, "another station's decisions")
        git(work, "fetch", "-q", "origin")

    def tool(self, root: Path, *words: str) -> subprocess.CompletedProcess:
        argv = [sys.executable, "-E", "-s", "-B", "-X", "utf8", str(root / SCRIPT), *words]
        return subprocess.run(argv, cwd=root, env=self.env, capture_output=True, text=True, encoding="utf-8",
                              stdin=subprocess.DEVNULL, timeout=120)

    def answer(self, root: Path, *words: str) -> dict:
        out = self.tool(root, *words)
        self.assertEqual(out.returncode, 0, out.stderr)
        lines = out.stdout.splitlines()
        return {"next": lines[0], "lines": lines, "text": out.stdout,
                **{k: line.split(": ", 1)[1] for line in lines
                   for k in ("working tree", "HEAD", "origin/master", "decision files") if line.startswith(k)}}


# --- part one: the script --------------------------------------------------------------------------------------------

class Sources(Fixture):
    def test_a_higher_number_only_on_origin(self) -> None:
        up = self.upstream(decisions=range(1, 6))
        work = self.clone(up)
        self.advance(up, work, decisions=range(1, 10))
        got = self.answer(work)
        self.assertEqual(got["next"], "next: D10")
        self.assertEqual(got["working tree"], "D5")
        self.assertEqual(got["HEAD"], "D5")
        self.assertEqual(got["origin/master"], "D9")
        self.assertNotIn("warning", got["text"])
        head = git(work, "rev-parse", "HEAD").stdout.strip()
        origin = git(work, "rev-parse", "origin/master").stdout.strip()
        self.assertIn(f"HEAD {head[:12]}: D5", got["lines"])
        self.assertIn(f"origin/master {origin[:12]} (as last fetched; not fetched now): D9", got["lines"])

    def test_a_higher_number_only_in_the_working_tree(self) -> None:
        work = self.clone(self.upstream(decisions=range(1, 6)))
        write(work / REG, register([*range(1, 6), 12]))
        got = self.answer(work)
        self.assertEqual(got["next"], "next: D13")
        self.assertEqual(got["working tree"], "D12")
        self.assertEqual(got["HEAD"], "D5")
        self.assertEqual(got["origin/master"], "D5")

    def test_a_higher_number_only_in_head(self) -> None:
        work = self.clone(self.upstream(decisions=range(1, 6)))
        write(work / REG, register(range(1, 9)))
        commit(work, "decisions committed here, not pushed")
        write(work / REG, register(range(1, 6)))          # and taken out of the working tree again
        got = self.answer(work)
        self.assertEqual(got["next"], "next: D9")
        self.assertEqual((got["working tree"], got["HEAD"], got["origin/master"]), ("D5", "D8", "D5"))

    def test_an_absent_origin_ref(self) -> None:
        up = self.upstream(decisions=range(1, 7))          # a repository with no remote at all
        got = self.answer(up)
        self.assertEqual(got["next"], "next: D7")
        self.assertIn("origin/master: absent — no ref refs/remotes/origin/master in this clone", got["lines"])
        self.assertEqual(got["lines"][-1], "warning: the number counts only the sources read; "
                                           "origin/master may hold a higher one")

    def test_the_origin_branch_is_the_main_branch_from_the_variable(self) -> None:
        # The fixture holds the reader and no deployment.yaml: the branch is the variable's, `main` without it.
        up = self.upstream(decisions=range(1, 6))
        git(up, "checkout", "-q", "-b", "trunk-under-test")
        write(up / REG, register(range(1, 10)))
        commit(up, "the main branch of another deployment")
        git(up, "checkout", "-q", "master")
        work = self.clone(up)
        self.env[MAIN_BRANCH_ENV] = "trunk-under-test"
        got = self.answer(work)
        self.assertEqual(got["next"], "next: D10")
        trunk = git(work, "rev-parse", "origin/trunk-under-test").stdout.strip()
        self.assertIn(f"origin/trunk-under-test {trunk[:12]} (as last fetched; not fetched now): D9", got["lines"])
        self.env[MAIN_BRANCH_ENV] = "master"
        self.assertEqual(self.answer(work)["origin/master"], "D5")
        del self.env[MAIN_BRANCH_ENV]
        got = self.answer(work)
        self.assertEqual(got["next"], "next: D6")
        self.assertIn("origin/main: absent — no ref refs/remotes/origin/main in this clone", got["lines"])

    def test_a_register_missing_from_one_source(self) -> None:
        work = self.clone(self.upstream(decisions=range(1, 4)))
        (work / REG).unlink()
        got = self.answer(work)
        self.assertEqual(got["next"], "next: D4")
        self.assertEqual(got["working tree"], "absent — the register is not in the working tree")

    def test_the_rule_series_counts_only_its_rows(self) -> None:
        work = self.clone(self.upstream(decisions=range(1, 30), rules=(1, 2, 3)))
        got = self.answer(work, "--series=reguly-rejestru-decyzji")
        self.assertEqual(got["next"], "next: R4")
        self.assertEqual(got["lines"][1], f"series: reguly-rejestru-decyzji — rows of {REG}, as declared in "
                                          "tools/sync-git/config.yaml")

    def test_a_series_with_no_row_yet_starts_at_one(self) -> None:
        work = self.clone(self.upstream(rules=()))
        got = self.answer(work, "--series", "reguly-rejestru-decyzji")
        self.assertEqual(got["next"], "next: R1")
        self.assertEqual(got["working tree"], "no row of this series")

    def test_prose_and_other_columns_do_not_count(self) -> None:
        got = self.answer(self.clone(self.upstream(decisions=range(1, 3))))
        self.assertEqual(got["next"], "next: D3")       # not D999 from the prose, not D998 from a second column
        self.assertEqual(got["decision files"], "no decision file of this series")


DECISIONS = "context/projects/EXAMPLE/decisions"


def decision(number: str, body: str = "") -> str:
    return f"---\nid: {number}\ntitle: \"A fictional decision. {MARK}\"\nstatus: accepted\n---\n\n## Decyzja\n\n{body}\n"


class DecisionFiles(Fixture):
    """Since the register moves to one file per decision (LABS-551), a decision file the view does not show yet holds
    its number too — the decisions tool's `new` takes its number from here."""

    def test_a_higher_number_only_in_a_decision_file(self) -> None:
        work = self.clone(self.upstream(decisions=range(1, 6)))
        write(work / DECISIONS / "export-runs-nightly.md", decision("D12"))
        write(work / DECISIONS / "flat-csv.md", decision("'D7'"))
        got = self.answer(work)
        self.assertEqual(got["next"], "next: D13")
        self.assertEqual(got["decision files"], "D12")
        self.assertEqual((got["working tree"], got["HEAD"], got["origin/master"]), ("D5", "D5", "D5"))
        self.assertIn("decision files in every decisions/ folder: D12", got["lines"])
        self.assertNotIn("warning", got["text"])
        self.assertNotIn(MARK, got["text"])

    def test_only_the_header_and_only_the_series_count(self) -> None:
        work = self.clone(self.upstream(decisions=range(1, 6), rules=(1, 2)))
        write(work / DECISIONS / "a-rule.md", decision("R9"))
        write(work / DECISIONS / "prose.md", decision("D3", body="id: D40\n\nMentions D41."))
        write(work / DECISIONS / "notes.txt", "id: D50\n")
        write(work / DECISIONS / "no-header.md", "id: D60\n")
        self.assertEqual(self.answer(work)["next"], "next: D6")
        got = self.answer(work, "--series=reguly-rejestru-decyzji")
        self.assertEqual((got["next"], got["decision files"]), ("next: R10", "R9"))

    def test_the_files_alone_give_no_number(self) -> None:
        moved = "moved/data/register.md"
        up = self.upstream(declaration=DECLARATION.replace(f"registry: {REG}", f"registry: {moved}", 1))
        write(up / "moved/decisions/x.md", decision("D30"))
        out = self.tool(up)
        self.assertEqual(out.returncode, 1, out.stdout)
        self.assertIn("decision files in every decisions/ folder: D30", out.stderr)
        self.assertIn("the register could be read in none of its copies, so no number is given", out.stderr)

    def test_a_decision_file_leading_out_of_the_repository_is_not_read(self) -> None:
        work = self.clone(self.upstream(decisions=range(1, 5)))
        outside = self.base / "outside.md"
        write(outside, decision("D99"))
        (work / DECISIONS).mkdir(parents=True)
        (work / DECISIONS / "linked.md").symlink_to(outside)
        got = self.answer(work)
        self.assertEqual(got["next"], "next: D5")
        self.assertEqual(got["decision files"],
                         f"unsettled — the decision file {DECISIONS}/linked.md leads outside the repository")
        self.assertIn("decision files in every decisions/ folder may hold a higher one", got["lines"][-1])

    def test_every_decisions_folder_counts_and_an_index_or_a_tool_folder_does_not(self) -> None:
        # One series over the company, its departments and projects (LABS-773): the series register's own folder holds
        # no decision file, so the files of every entity count.
        work = self.clone(self.upstream(decisions=range(1, 6)))
        write(work / "company/decisions/a-company-decision.md", decision("D40"))
        write(work / "departments/SALES/decisions/a-department-decision.md", decision("D33"))
        write(work / "context/decisions/_index.md", decision("D90"))
        write(work / "tools/decisions/README.md", "# a tool\n\nid: D80\n")
        write(work / "company/decisions/sub/nested.md", decision("D70"))
        got = self.answer(work)
        self.assertEqual((got["next"], got["decision files"]), ("next: D41", "D40"))

    def test_the_decisions_tool_names_its_register_and_folder(self) -> None:
        work = self.clone(self.upstream(decisions=range(1, 5)))
        write(work / "elsewhere/view.md", register(range(1, 21)))
        write(work / "elsewhere/files/x.md", decision("D25"))
        number, text = decision_number.number_for(work, "elsewhere/view.md", "D", folder="elsewhere/files")
        self.assertEqual(number, "D26")
        self.assertIn("decision files in elsewhere/files: D25", text)
        self.assertEqual(decision_number.number_for(work, REG, "R")[0], "R3")
        with self.assertRaises(decision_number.Refused):
            decision_number.number_for(work, REG, "X")


class Draws:
    """A stand-in for id_alloc's generator of draws: the numbers given, in order, then the last one forever."""

    def __init__(self, *numbers: int):
        self.numbers = list(numbers)

    def randint(self, low: int, high: int) -> int:
        number = self.numbers.pop(0) if len(self.numbers) > 1 else self.numbers[0]
        assert low <= number <= high
        return number


DRAWN_DECLARATION = DECLARATION.replace(
    "    reference: '\\bD(?P<num>\\d+)\\b'\n",
    "    reference: '\\bD(?P<num>\\d+)\\b'\n"
    "    drawn_entry: '^\\|\\s*(?P<id>[a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*-D\\d{4})\\s*\\|'\n"
    "    drawn_reference: '(?<![\\w-])(?P<id>[a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*-D\\d{4})(?![\\w-])'\n", 1)
TASK_MODULES = ["tools/tasks/id_alloc.py", "tools/tasks/layout.py", "tools/tasks/task_header.py"]


def contract() -> str:
    """A task contract with the company `company` and departments under `departments/` — the layout a prefix comes from."""
    schema = yaml.safe_load((REPO / "tools/_neutral/tools/tasks/schema.yaml").read_text(encoding="utf-8"))
    schema.pop("template_example_entity", None)
    schema.update(entity_roots=[], company="company", foundation_prefix="sa", registry_path="registry/tasks",
                  departments={"roots": ["departments"], "marker": "box.yaml", "projects_dir": "projects"})
    return yaml.safe_dump(schema, allow_unicode=True)


class DrawnIds(Fixture):
    """Under `id_scheme: entity-random` a decision's id is drawn, `<entity prefix>-D<NNNN>`, and taken only when no
    copy of the register and no decision file holds it."""

    def entity_layout(self, root: Path) -> None:
        write(root / "tools/tasks/schema.yaml", contract())
        write(root / "company/status.md", "# Firma\n")
        write(root / "company/company.yaml", "prefix: org\n")
        write(root / "departments/ALPHA/box.yaml", "name: ALPHA\nprefix: alpha\n")

    def draws(self, *numbers: int) -> None:
        alloc = decision_number._id_alloc()
        patched = mock.patch.object(alloc, "RNG", Draws(*numbers))
        patched.start()
        self.addCleanup(patched.stop)

    def test_a_draw_skips_what_the_register_and_the_files_hold_and_the_report_says_where(self) -> None:
        up = self.upstream(decisions=range(1, 3))
        write(up / "elsewhere/view.md", "| org-D4821 | 2026-10-25 | x |\n| alpha-D5000 | 2026-10-25 | y |\n")
        commit(up, "drawn rows")
        work = self.clone(up)
        self.entity_layout(work)
        write(work / "elsewhere/view.md", "| org-D4821 | 2026-10-25 | x |\n| alpha-D5000 | 2026-10-25 | y |\n"
                                          "| org-D5000 | 2026-10-26 | z |\n")
        write(work / "departments/ALPHA/decisions/x.md", decision("alpha-D6000"))
        write(work / "company/decisions/y.md", decision("org-D6000"))
        self.draws(4821, 5000, 6000, 7000)
        drawn, text = decision_number.draw_for(work, "elsewhere/view.md", "D", "company", taken={"org-D9999"})
        self.assertEqual(drawn, "org-D7000")
        lines = text.splitlines()
        self.assertEqual(lines[0], "next: org-D7000")
        self.assertIn("working tree: 2 id(s) under org-D", lines)
        self.assertTrue(any(line.startswith("HEAD ") and line.endswith(": 1 id(s) under org-D") for line in lines), text)
        self.assertIn("decision files in every decisions/ folder: 1 id(s) under org-D", lines)
        self.assertNotIn("warning", text)
        self.draws(9999, 1234)
        self.assertEqual(decision_number.draw_for(work, "elsewhere/view.md", "D", "company", taken={"org-D9999"})[0],
                         "org-D1234")
        # A project draws under its department's prefix, against the department's ids too.
        (work / "departments/ALPHA/projects/BETA").mkdir(parents=True)
        self.draws(5000, 6000, 4821)
        self.assertEqual(decision_number.draw_for(work, "elsewhere/view.md", "D", "departments/ALPHA/projects/BETA")[0],
                         "alpha-D4821")

    def test_an_entity_with_no_prefix_or_no_entity_is_refused(self) -> None:
        work = self.clone(self.upstream(decisions=range(1, 3)))
        self.entity_layout(work)
        write(work / "company/company.yaml", "processes: []\n")
        with self.assertRaisesRegex(decision_number.Refused, "company/company.yaml"):
            decision_number.draw_for(work, REG, "D", "company")
        with self.assertRaisesRegex(decision_number.Refused, "not an entity"):
            decision_number.draw_for(work, REG, "D", "elsewhere")
        with self.assertRaisesRegex(decision_number.Refused, "not a folder of the repository"):
            decision_number.draw_for(work, REG, "D", "../outside")

    def test_a_declaration_with_no_drawn_rows_is_refused(self) -> None:
        work = self.clone(self.upstream(decisions=range(1, 3)))
        self.entity_layout(work)
        counter = decision_number.counter_for("decyzje", Path(decision_number.common.DEFAULT_CONFIG))
        counter = {k: v for k, v in counter.items() if not k.startswith("drawn_")}
        with self.assertRaisesRegex(decision_number.Refused, "no `drawn_entry`"):
            decision_number.drawn_sources(work, counter)

    def scheme_repo(self, scheme: str | None) -> Path:
        up = self.upstream(decisions=range(1, 3), declaration=DRAWN_DECLARATION)
        for rel in TASK_MODULES:
            (up / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / rel, up / rel)
        self.entity_layout(up)
        if scheme:
            write(up / "tools/decisions/config.yaml", f"id_scheme: {scheme}\nschema: tools/tasks/schema.yaml\n")
        commit(up, "the layout")
        return self.clone(up)

    def test_the_command_line_draws_only_under_entity_random_and_only_with_an_entity(self) -> None:
        work = self.scheme_repo("entity-random")
        out = self.tool(work)
        self.assertEqual(out.returncode, 1, out.stdout)
        self.assertIn("name the entity with --entity", out.stderr)
        out = self.tool(work, "--entity", "company")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertRegex(out.stdout.splitlines()[0], r"^next: org-D[1-9]\d{3}$")
        self.assertIn("drawn under `org-D` (the entity `company`)", out.stdout)
        out = self.tool(work, "--entity", "company", "--series", "reguly-rejestru-decyzji")
        self.assertEqual(out.returncode, 1)
        self.assertIn("takes no drawn ids", out.stderr)
        self.assertEqual(self.answer(work, "--series", "reguly-rejestru-decyzji")["next"], "next: R3")

    def test_the_sequential_scheme_refuses_an_entity_and_keeps_its_number(self) -> None:
        work = self.scheme_repo(None)
        out = self.tool(work, "--entity", "company")
        self.assertEqual(out.returncode, 1)
        self.assertIn("`id_scheme: sequential`", out.stderr)
        self.assertEqual(self.answer(work)["next"], "next: D3")


class Invariants(Fixture):
    def test_no_network_in_a_partial_clone(self) -> None:
        up = self.upstream(decisions=range(1, 6))
        work = self.clone(up, partial=True)
        self.advance(up, work, decisions=range(1, 8))
        spec = f"origin/master:{REG}"
        self.assertTrue(missing_blob(work, spec), "the fixture must leave origin's copy of the register unfetched")
        got = self.answer(work)
        self.assertEqual(got["next"], "next: D6")
        self.assertTrue(got["origin/master"].startswith("unsettled — the register's copy at this commit is not on "
                                                        "this computer, and this tool does not download it"),
                        got["origin/master"])
        self.assertIn("warning: the number counts only the sources read; origin/master may hold a higher one",
                      got["lines"])
        self.assertTrue(missing_blob(work, spec), "the tool downloaded the register")
        # The control: the copy was within reach — a plain git read downloads it from the stand-in origin.
        self.assertEqual(git(work, "cat-file", "-e", spec, check=False).returncode, 0)
        self.assertEqual(self.answer(work)["next"], "next: D8")

    def test_it_writes_nothing(self) -> None:
        up = self.upstream()
        work = self.clone(up)
        self.advance(up, work, decisions=range(1, 9))
        write(work / REG, register(range(1, 7)))           # one change of the working tree, to keep as it is

        def state() -> tuple:
            git_dir = work / ".git"
            files = sorted((p.relative_to(git_dir).as_posix(), p.stat().st_size, p.stat().st_mtime_ns)
                           for p in git_dir.rglob("*") if p.is_file())
            return (git(work, "status", "--porcelain", "--untracked-files=all", "--ignored").stdout,
                    git(work, "for-each-ref").stdout, files)

        before = state()
        for words in ((), ("--series=reguly-rejestru-decyzji",)):
            self.assertEqual(self.tool(work, *words).returncode, 0)
        self.assertEqual(state(), before)

    def test_it_prints_no_row(self) -> None:
        up = self.upstream(decisions=range(1, 40), rules=range(1, 10))
        work = self.clone(up)
        self.advance(up, work, decisions=range(1, 45))
        for words in ((), ("--series=reguly-rejestru-decyzji",)):
            out = self.tool(work, *words)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertNotIn(MARK, out.stdout + out.stderr)
            self.assertNotIn("fictional", out.stdout + out.stderr)
            self.assertLessEqual(len(out.stdout.splitlines()), 6)

    def test_only_the_served_series(self) -> None:
        work = self.clone(self.upstream())
        for words, code, text in ((("--series=sprawdzenia-lintera",), 1, "is not served"),
                                  (("--series=../decision-register.md",), 1, "is not served"),
                                  (("--series=decyzje;rm -rf /",), 1, "is not served"),
                                  (("--ser=decyzje",), 2, "unrecognized arguments"),
                                  (("--series=decyzje", "--root=/"), 2, "unrecognized arguments")):
            with self.subTest(words=words):
                out = self.tool(work, *words)
                self.assertEqual(out.returncode, code, out.stdout)
                self.assertEqual(out.stdout, "")
                self.assertIn(text, out.stderr)

    def test_a_series_the_declaration_does_not_name(self) -> None:
        declaration = DECLARATION.split("  - name: reguly-rejestru-decyzji")[0]
        work = self.clone(self.upstream(declaration=declaration))
        out = self.tool(work, "--series=reguly-rejestru-decyzji")
        self.assertEqual(out.returncode, 1, out.stdout)
        self.assertIn("names no counter `reguly-rejestru-decyzji`", out.stderr)
        self.assertEqual(self.answer(work)["next"], "next: D6")

    def test_a_declared_path_out_of_the_repository_is_refused(self) -> None:
        for path in ("../outside.md", "/etc/hosts", "context/../../outside.md"):
            with self.subTest(path=path):
                shutil.rmtree(self.base / "upstream", ignore_errors=True)
                up = self.upstream(declaration=DECLARATION.replace(f"registry: {REG}", f"registry: {path}", 1))
                out = self.tool(up)
                self.assertEqual(out.returncode, 1, out.stdout)
                self.assertIn("not a path inside the repository", out.stderr)

    def test_a_link_out_of_the_repository_is_not_read(self) -> None:
        work = self.clone(self.upstream(decisions=range(1, 5)))
        outside = self.base / "outside.md"
        write(outside, register(range(1, 99)))
        (work / REG).unlink()
        (work / REG).symlink_to(outside)
        got = self.answer(work)
        self.assertEqual(got["working tree"], "unsettled — the register's path leads outside the repository")
        self.assertEqual(got["next"], "next: D5")

    def test_a_register_in_no_source(self) -> None:
        up = self.upstream(declaration=DECLARATION.replace(f"registry: {REG}", "registry: moved/register.md", 1))
        out = self.tool(up)
        self.assertEqual(out.returncode, 1, out.stdout)
        self.assertEqual(out.stdout, "")
        self.assertIn("working tree: absent — the register is not in the working tree", out.stderr)
        self.assertIn("the register could be read in none of its copies, so no number is given", out.stderr)

    def test_the_size_bound(self) -> None:
        work = self.clone(self.upstream(decisions=range(1, 6)))
        counter = decision_number.counter_for("decyzje", work / "tools/sync-git/config.yaml")
        size = len(register(range(1, 6)).encode("utf-8"))
        within = decision_number.sources(work, counter, limit=size)
        self.assertEqual([s.status for s in within], ["read"] * 4)
        past = decision_number.sources(work, counter, limit=size - 1)
        self.assertEqual([s.status for s in past], ["unsettled"] * 3 + ["read"])  # no decision file: read, empty
        for s in past[:3]:
            self.assertEqual(s.why, f"the register is larger than {size - 1} bytes ({size}) and was not read")
        answered, text = decision_number.report(counter, past, "tools/sync-git/config.yaml")
        self.assertFalse(answered)
        self.assertNotIn("next:", text)
        self.assertEqual(decision_number.MAX_BYTES, 16 * 1024 * 1024)

    def test_git_runs_with_no_network_and_no_configuration_from_outside(self) -> None:
        env = decision_number.git_env()
        self.assertEqual(env["GIT_NO_LAZY_FETCH"], "1")
        self.assertEqual(env["GIT_ALLOW_PROTOCOL"], "x-no-network")
        self.assertFalse([k for k in env if k.startswith("GIT_") and k not in
                          ("GIT_NO_LAZY_FETCH", "GIT_ALLOW_PROTOCOL", "GIT_TERMINAL_PROMPT", "GIT_OPTIONAL_LOCKS")])
        options = " ".join(decision_number.GIT_OPTIONS)
        for protocol in ("file", "git", "ssh", "http", "https", "ext"):
            self.assertIn(f"protocol.{protocol}.allow=never", options)
        self.assertIn("protocol.allow=never", options)






if __name__ == "__main__":
    unittest.main()
